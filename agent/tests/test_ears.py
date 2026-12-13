"""Ears: the endpointer, the WebRTC VAD on WAV fixtures, MicSource and its runtime wiring.

No audio hardware: ``WavMic`` plays WAV fixtures (speech-like audio synthesized here: a
harmonic voice with syllable rhythm over a quiet noise floor), and a fake ``sounddevice``
stands in for PortAudio.
"""

import asyncio
import contextlib
import io
import math
import random
import sys
import threading
import types
import wave
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest

from jarvis_agent.config import ConfigError, load_config
from jarvis_agent.ears import (
    Endpointer,
    EndReason,
    ListenSettings,
    MicSource,
    SoundDeviceMic,
    WavMic,
    WebRtcVad,
)
from jarvis_agent.ears import source as ears_source
from jarvis_agent.ears.device import SAMPLE_RATE, read_pcm
from jarvis_agent.ears.vad import FRAME_MS, TAIL_MS
from jarvis_agent.loop import Cancel, Transcript, Utterance, Wake
from jarvis_agent.runtime import start_runtime

FRAME_BYTES = SAMPLE_RATE * FRAME_MS // 1000 * 2

pytestmark = pytest.mark.anyio

# ---- fixtures: synthesized WAVs -----------------------------------------------------------


def _voice(seconds: float, f0: float = 140.0) -> list[float]:
    """A voiced sound: harmonics of ``f0``, amplitude-modulated at a syllable rate."""
    out = []
    for n in range(int(seconds * SAMPLE_RATE)):
        t = n / SAMPLE_RATE
        envelope = 0.6 + 0.4 * math.sin(2 * math.pi * 4 * t)
        harmonics = sum(math.sin(2 * math.pi * f0 * k * t) / k for k in range(1, 12))
        out.append(3000 * envelope * harmonics)
    return out


def _quiet(seconds: float) -> list[float]:
    rnd = random.Random(7)
    return [rnd.gauss(0, 30) for _ in range(int(seconds * SAMPLE_RATE))]


def _wav(path: Path, *parts: list[float]) -> Path:
    samples = [max(-32768, min(32767, round(s))) for part in parts for s in part]
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(b"".join(s.to_bytes(2, "little", signed=True) for s in samples))
    return path


@pytest.fixture(scope="module")
def wavs(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    root = tmp_path_factory.mktemp("wavs")
    return {
        # 0.5 s of room, 1.5 s of speech
        "speech": _wav(root / "speech.wav", _quiet(0.5), _voice(1.5)),
        # speech, a 0.5 s pause mid-sentence, more speech
        "pause": _wav(root / "pause.wav", _quiet(0.5), _voice(1.0), _quiet(0.5), _voice(1.0)),
        "silence": _wav(root / "silence.wav", _quiet(2.0)),
    }


def _ms(wav: bytes) -> int:
    with wave.open(io.BytesIO(wav), "rb") as w:
        return w.getnframes() * 1000 // w.getframerate()


# ---- Endpointer ---------------------------------------------------------------------------

FRAME = b"\x00" * FRAME_BYTES


def _run(endpointer: Endpointer, pattern: str) -> tuple[EndReason | None, int]:
    """Push ``pattern`` (``#`` voiced, ``.`` not); the reason and the frame it ended on."""
    for i, mark in enumerate(pattern):
        if (reason := endpointer.push(FRAME, mark == "#")) is not None:
            return reason, i
    return None, len(pattern)


def _endpointer(
    *, end_silence_ms: int = 600, listen_timeout_ms: int = 3000, max_ms: int = 6000
) -> Endpointer:
    return Endpointer(
        end_silence_ms=end_silence_ms, listen_timeout_ms=listen_timeout_ms, max_ms=max_ms
    )


def test_speech_ends_after_the_silence_and_keeps_pre_roll_and_a_short_tail() -> None:
    endpointer = _endpointer()
    reason, at = _run(endpointer, "." * 20 + "#" * 30 + "." * 40)
    assert reason is EndReason.SILENCE
    assert at == 20 + 30 + 600 // FRAME_MS - 1  # exactly end_silence_ms after the speech
    frames = len(endpointer.audio()) // FRAME_BYTES
    # Speech starts after 8 voiced frames (80% of 300 ms); kept from then: 300 ms window +
    # 300 ms pre-roll (12 room frames, 8 speech), the other 22 speech frames, a 300 ms tail.
    assert frames == 12 + 30 + TAIL_MS // FRAME_MS


def test_a_pause_shorter_than_the_end_silence_does_not_end_the_turn() -> None:
    reason, _ = _run(_endpointer(), "#" * 20 + "." * 15 + "#" * 20)
    assert reason is None


def test_a_short_noise_blip_does_not_start_speech() -> None:
    endpointer = _endpointer()
    _run(endpointer, "..###......#.#....")
    assert not endpointer.speech_started


def test_no_speech_before_the_listen_timeout() -> None:
    reason, at = _run(_endpointer(listen_timeout_ms=900), "." * 100)
    assert (reason, at) == (EndReason.NO_SPEECH, 900 // FRAME_MS - 1)


def test_a_turn_that_never_goes_quiet_ends_at_max_length() -> None:
    reason, _ = _run(_endpointer(max_ms=1500), "#" * 100)
    assert reason is EndReason.MAX_LENGTH


# ---- the WebRTC VAD on the fixtures -------------------------------------------------------


def _voiced(path: Path) -> list[bool]:
    vad, pcm = WebRtcVad(3, SAMPLE_RATE), read_pcm(path)
    return [vad.is_speech(pcm[i : i + FRAME_BYTES]) for i in range(0, len(pcm), FRAME_BYTES)]


def test_webrtc_vad_hears_the_voice_and_not_the_room(wavs: dict[str, Path]) -> None:
    voiced = _voiced(wavs["speech"])
    room, speech = voiced[2:16], voiced[17:]  # skip the detector's first frames (it adapts)
    assert sum(room) <= 1
    assert sum(speech) >= 0.9 * len(speech)


def test_wav_mic_needs_16khz_mono(tmp_path: Path) -> None:
    with wave.open(str(tmp_path / "a.wav"), "wb") as wav:
        wav.setnchannels(2)
        wav.setsampwidth(2)
        wav.setframerate(44_100)
        wav.writeframes(b"\x00" * 400)
    with pytest.raises(ValueError, match="16000 Hz mono"):
        WavMic(tmp_path / "a.wav")


# ---- MicSource ----------------------------------------------------------------------------


async def _events(source: MicSource, count: int) -> list[Any]:
    out: list[Any] = []
    async with asyncio.timeout(5):
        async for event in source.events():
            out.append(event)
            if len(out) == count:
                break
    return out


async def test_start_listening_reports_wake_then_the_utterance(wavs: dict[str, Path]) -> None:
    clock = iter([10.0, 12.5, 12.5])
    source = MicSource(WavMic(wavs["speech"]), clock=lambda: next(clock))
    assert source.start_listening()
    assert source.listening
    assert not source.start_listening()  # a press while listening is ignored (#294)
    wake, utterance = await _events(source, 2)
    assert wake == Wake()
    assert isinstance(utterance, Utterance)
    assert utterance.audio is not None and utterance.audio_format == "wav"
    # The 1.5 s of speech, plus at most the pre-roll and the tail
    assert 1500 <= _ms(utterance.audio) <= 1500 + 300 + TAIL_MS + 200  # + VAD hangover
    assert not source.listening
    turn = source.last_turn
    assert turn is not None
    assert (turn.ended_at, turn.reason) == (12.5, EndReason.SILENCE)
    await source.aclose()


@pytest.mark.parametrize(("end_silence_ms", "whole"), [(800, True), (300, False)])
async def test_end_silence_is_the_config_value(
    wavs: dict[str, Path], end_silence_ms: int, whole: bool
) -> None:
    """A 0.5 s pause: the default keeps listening, a short end silence cuts it there."""
    settings = ListenSettings(end_silence_ms=end_silence_ms)
    source = MicSource(WavMic(wavs["pause"]), settings)
    source.start_listening()
    _, utterance = await _events(source, 2)
    assert (_ms(utterance.audio) >= 2500) is whole
    await source.aclose()


async def test_nobody_speaks_before_the_timeout_cancels(wavs: dict[str, Path]) -> None:
    source = MicSource(WavMic(wavs["silence"]), ListenSettings(listen_timeout_s=1.0))
    source.start_listening()
    assert await _events(source, 2) == [Wake(), Cancel()]
    assert source.last_turn is None
    assert source.start_listening()  # free to listen again
    await source.aclose()


class BrokenMic:
    async def chunks(self) -> AsyncIterator[bytes]:
        raise OSError("PortAudio library not found")
        yield b""  # pragma: no cover


class SilentMic:
    """A device that opens and then never delivers audio."""

    async def chunks(self) -> AsyncIterator[bytes]:
        await asyncio.Event().wait()
        yield b""  # pragma: no cover


async def test_a_mic_that_fails_to_open_cancels() -> None:
    source = MicSource(BrokenMic())
    source.start_listening()
    assert await _events(source, 2) == [Wake(), Cancel()]
    assert not source.listening
    await source.aclose()


async def test_a_stalled_mic_cancels(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ears_source, "STALL_S", 0.05)
    source = MicSource(SilentMic())
    source.start_listening()
    assert await _events(source, 2) == [Wake(), Cancel()]
    await source.aclose()


async def test_aclose_stops_capture_and_ends_events() -> None:
    source = MicSource(SilentMic())
    source.start_listening()
    await source.aclose()
    assert not source.listening
    assert not source.start_listening()
    assert [e async for e in source.events()] == [Wake()]


# ---- SoundDeviceMic with a fake PortAudio -------------------------------------------------


class FakeStream:
    """Calls back from its own thread, like PortAudio."""

    instances: list[FakeStream] = []

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.closed = threading.Event()
        FakeStream.instances.append(self)

    def start(self) -> None:
        def run() -> None:
            n = 0
            while not self.closed.is_set() and n < 1000:
                self.kwargs["callback"](bytes([n % 256]) * 960, 480, None, None)
                n += 1
                self.closed.wait(0.001)

        threading.Thread(target=run, daemon=True).start()

    def close(self) -> None:
        self.closed.set()


@pytest.fixture
def fake_sounddevice(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    FakeStream.instances.clear()
    monkeypatch.setitem(
        sys.modules, "sounddevice", types.SimpleNamespace(RawInputStream=FakeStream)
    )
    yield


async def test_sounddevice_mic_bridges_the_callback_thread(fake_sounddevice: None) -> None:
    mic = SoundDeviceMic("2")
    chunks: list[bytes] = []
    async with asyncio.timeout(5), contextlib.aclosing(mic.chunks()) as stream:
        async for chunk in stream:
            chunks.append(chunk)
            if len(chunks) == 3:
                break
    [fake] = FakeStream.instances
    assert fake.kwargs | {"callback": None} == {
        "samplerate": 16_000,
        "blocksize": 480,
        "device": 2,  # an index from config text
        "channels": 1,
        "dtype": "int16",
        "callback": None,
    }
    assert [c[0] for c in chunks] == [0, 1, 2]
    assert fake.closed.is_set()  # closing the iterator closes the stream


# ---- config and runtime -------------------------------------------------------------------


def test_listening_config_from_env_and_its_limits() -> None:
    config = load_config({"JARVIS_LISTEN_END_SILENCE_MS": "600", "JARVIS_MIC_DEVICE": "USB"})
    assert (config.listening.end_silence_ms, config.listening.mic_device) == (600, "USB")
    with pytest.raises(ConfigError, match="end_silence_ms"):
        load_config({"JARVIS_LISTEN_END_SILENCE_MS": "50"})
    assert load_config({}).listening.continue_window_s == 6.0
    config = load_config({"JARVIS_LISTEN_CONTINUE_WINDOW_S": "0"})  # 0 = never continue
    assert config.listening.continue_window_s == 0


@pytest.fixture
def agent_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_STATE_DB", ":memory:")
    for role in ("LLM", "STT", "TTS", "HEAVY_LLM"):
        monkeypatch.setenv(f"JARVIS_{role}_BACKEND", "mock")


async def test_runtime_listens_through_the_voice_loop(
    agent_env: None, wavs: dict[str, Path]
) -> None:
    runtime = await start_runtime(mic=WavMic(wavs["speech"]))
    heard = asyncio.Event()
    runtime.loop.subscribe(lambda e: heard.set() if isinstance(e, Transcript) else None)
    try:
        assert runtime.start_listening()
        async with asyncio.timeout(5):
            await heard.wait()
        assert runtime.mic is not None and runtime.mic.last_turn is not None
    finally:
        await runtime.aclose()


async def test_runtime_without_a_mic_does_not_listen(
    agent_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JARVIS_HW_MIC", "off")
    runtime = await start_runtime()
    try:
        assert runtime.mic is None
        assert not runtime.start_listening()
    finally:
        await runtime.aclose()


# The integration test's mic (#291): scripts/integration-test.sh mounts this file into the
# agent container. Synthesized like ``wavs`` above: 0.5 s room, 1.5 s voice, 0.3 s room.
VOICE_FIXTURE = Path(__file__).parent / "fixtures" / "voice-turn.wav"


async def test_a_wav_file_as_the_mic_runs_a_voice_turn(
    agent_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``mic_device = "wav:<path>"``: no probe, the real MicSource and VAD on the file,
    paced like a mic, replayed on every turn."""
    monkeypatch.setenv("JARVIS_MIC_DEVICE", f"wav:{VOICE_FIXTURE}")
    runtime = await start_runtime()
    heard: asyncio.Queue[str] = asyncio.Queue()
    runtime.loop.subscribe(
        lambda e: heard.put_nowait(e.text) if isinstance(e, Transcript) else None
    )
    try:
        assert runtime.start_listening()
        async with asyncio.timeout(10):
            assert await heard.get() == "mock transcript"
        assert runtime.mic is not None and runtime.mic.last_turn is not None
        assert runtime.mic.last_turn.reason is EndReason.SILENCE
    finally:
        await runtime.aclose()


async def test_a_wav_mic_is_off_when_the_mic_hardware_is(
    agent_env: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JARVIS_MIC_DEVICE", f"wav:{VOICE_FIXTURE}")
    monkeypatch.setenv("JARVIS_HW_MIC", "off")
    runtime = await start_runtime()
    try:
        assert runtime.mic is None
    finally:
        await runtime.aclose()
