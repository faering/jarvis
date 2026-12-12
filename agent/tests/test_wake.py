"""The wake word (#290): the shared mic stream, the detector, its config, runtime wiring and
the measurement tool. Fakes stand in for the mic and the engine; the real microWakeWord
engine only runs on silence and noise here (no recording of "Hey Jarvis" in the repo)."""

import asyncio
import contextlib
import random
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from test_ears import _quiet, _voice, _wav
from test_tracing import Spans, spans  # noqa: F401 (the fixture)

from jarvis_agent import runtime as runtime_module
from jarvis_agent.config import ConfigError, load_config
from jarvis_agent.ears import SharedMic, WakeWordSettings, WavMic
from jarvis_agent.ears import wake as wake_module
from jarvis_agent.ears.device import SAMPLE_RATE
from jarvis_agent.ears.measure import Scored, count_accepts, report, score_file
from jarvis_agent.ears.wake import MicroWakeWordEngine, WakeWordDetector, build_engine
from jarvis_agent.loop import LoopState, StateChanged, Transcript
from jarvis_agent.models import ModelEntry, load_catalogue
from jarvis_agent.runtime import start_runtime

pytestmark = pytest.mark.anyio

WAKE = b"W" * 960  # a chunk the fake engine scores 1.0
NOISE = b"\x01" * 960


class ListMic:
    """Plays fixed chunks, then waits (or ends, ``end=True``). Counts how often it opened."""

    def __init__(self, chunks: list[bytes], *, end: bool = False) -> None:
        self._chunks = chunks
        self._end = end
        self.opened = 0
        self.open_now = 0

    async def chunks(self) -> AsyncIterator[bytes]:
        self.opened += 1
        self.open_now += 1
        try:
            for chunk in self._chunks:
                yield chunk
                await asyncio.sleep(0)
            if not self._end:
                await asyncio.Event().wait()
        finally:
            self.open_now -= 1


class QueueMic:
    """A mic the test feeds chunk by chunk."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue[bytes] = asyncio.Queue()
        self.opened = 0

    async def chunks(self) -> AsyncIterator[bytes]:
        self.opened += 1
        while True:
            yield await self.queue.get()


class FakeEngine:
    name = "fake"
    default_threshold = 0.9

    def __init__(self) -> None:
        self.scored: list[bytes] = []
        self.resets = 0
        self.closed = False

    def score(self, pcm: bytes) -> float:
        self.scored.append(pcm)
        return 1.0 if pcm[:1] == b"W" else 0.1

    def reset(self) -> None:
        self.resets += 1

    def close(self) -> None:
        self.closed = True


async def _take(stream: AsyncIterator[bytes], n: int) -> list[bytes]:
    out = []
    async with asyncio.timeout(5):
        async for chunk in stream:
            out.append(chunk)
            if len(out) == n:
                break
    return out


async def _until(condition: object, timeout: float = 5.0) -> None:
    async with asyncio.timeout(timeout):
        while not condition():  # type: ignore[operator]
            await asyncio.sleep(0.005)


# ---- SharedMic ---------------------------------------------------------------------------


async def test_shared_mic_opens_the_device_once_for_every_reader() -> None:
    device = ListMic([bytes([n]) * 4 for n in range(6)])
    shared = SharedMic(device)
    first = contextlib.aclosing(shared.chunks())
    second = contextlib.aclosing(shared.chunks())
    async with first as a, second as b:
        got_a, got_b = await asyncio.gather(_take(a, 3), _take(b, 3))
        assert got_a == got_b == [bytes([n]) * 4 for n in range(3)]
        assert (device.opened, shared.readers, shared.open) == (1, 2, True)
    await asyncio.sleep(0)
    assert (shared.readers, shared.open, device.open_now) == (0, False, 0)  # last one closes it
    async with contextlib.aclosing(shared.chunks()) as again:
        await _take(again, 1)
    assert device.opened == 2  # the next reader opens it again


async def test_shared_mic_passes_the_end_and_errors_to_every_reader(tmp_path: Path) -> None:
    shared = SharedMic(ListMic([b"a", b"b"], end=True))

    async def read_all() -> list[bytes]:
        return [c async for c in shared.chunks()]

    results = await asyncio.gather(read_all(), read_all())
    assert results == [[b"a", b"b"], [b"a", b"b"]]

    class Broken:
        async def chunks(self) -> AsyncIterator[bytes]:
            raise OSError("PortAudio library not found")
            yield b""  # pragma: no cover

    broken = SharedMic(Broken())
    with pytest.raises(OSError, match="PortAudio"):
        async for _ in broken.chunks():
            pass
    assert not broken.open


async def test_a_slow_reader_drops_only_its_own_chunks() -> None:
    shared = SharedMic(ListMic([bytes([n]) for n in range(10)], end=True), backlog=2)
    slow = shared.chunks()
    first = await anext(slow)  # registered, then stops reading for a while
    fast = [c async for c in shared.chunks()]
    rest = [c async for c in slow]
    assert first == b"\x00"
    assert len(fast) >= 8  # it joined a chunk late, then read everything
    assert len(rest) <= 2 + 1  # its backlog, then the end


# ---- the detector ------------------------------------------------------------------------


def _detector(
    mic: object, engine: FakeEngine, *, paused: bool = False, cooldown_s: float = 2.0
) -> tuple[WakeWordDetector, list[str | None]]:
    state = {"paused": paused}
    detector = WakeWordDetector(
        mic,  # type: ignore[arg-type]
        engine,
        WakeWordSettings(enabled=True, cooldown_s=cooldown_s),
        paused=lambda: state["paused"],
        model="micro-hey-jarvis",
    )
    detector.state = state  # type: ignore[attr-defined]
    return detector, []


async def test_a_wake_word_starts_a_turn_inside_a_wake_span(spans: Spans) -> None:  # noqa: F811
    engine = FakeEngine()
    detector, calls = _detector(ListMic([NOISE, WAKE, NOISE]), engine)
    detector.start(lambda trace_id: calls.append(trace_id) or True)
    await _until(lambda: len(engine.scored) == 3)
    await detector.aclose()
    [trace_id] = calls
    wake = spans.one("wake")
    assert wake["trace_id"] == trace_id  # the turn continues the wake's trace
    assert (wake["model"], wake["score"], wake["threshold"], wake["started"]) == (
        "micro-hey-jarvis",
        1.0,
        0.9,  # the model's own cutoff: no threshold in config
        True,
    )
    assert detector.detections == 1 and detector.last_score == 1.0
    assert engine.resets == 1  # after the detection: the wake word is still in its window
    assert engine.closed


async def test_the_cooldown_makes_one_wake_word_one_turn() -> None:
    engine = FakeEngine()
    detector, calls = _detector(ListMic([WAKE, WAKE, NOISE, WAKE]), engine)
    detector.start(lambda trace_id: calls.append(trace_id) or False)
    await _until(lambda: len(engine.scored) == 4)
    await detector.aclose()
    assert len(calls) == 1


async def test_the_threshold_comes_from_config() -> None:
    settings = WakeWordSettings(enabled=True, threshold=0.05)
    detector = WakeWordDetector(ListMic([]), FakeEngine(), settings, paused=lambda: False)
    assert detector.threshold == 0.05


async def test_paused_while_a_turn_listens_then_reset() -> None:
    engine = FakeEngine()
    mic = ListMic([WAKE, WAKE, NOISE])
    detector, calls = _detector(mic, engine, paused=True)
    detector.start(lambda trace_id: calls.append(trace_id) or True)
    await _until(lambda: mic.opened == 1)
    await asyncio.sleep(0.05)
    assert engine.scored == [] and calls == []  # no inference while paused
    await detector.aclose()

    # The wake word starts a turn: the detector pauses until it ends, then resets.
    engine, mic = FakeEngine(), QueueMic()
    detector, calls = _detector(mic, engine)
    state = detector.state  # type: ignore[attr-defined]

    def start_listening(trace_id: str | None) -> bool:
        calls.append(trace_id)
        state["paused"] = True
        return True

    detector.start(start_listening)
    for chunk in (WAKE, NOISE, WAKE):  # the turn hears these, the detector doesn't
        mic.queue.put_nowait(chunk)
    await _until(lambda: mic.queue.empty())
    await asyncio.sleep(0.02)
    assert engine.scored == [WAKE] and engine.resets == 0
    state["paused"] = False  # the turn ended
    mic.queue.put_nowait(NOISE)
    await _until(lambda: len(engine.scored) == 2)
    await detector.aclose()
    assert engine.resets == 1 and engine.scored[1] == NOISE and len(calls) == 1


async def test_a_failing_mic_is_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wake_module, "RETRY_S", 0.01)
    opened = 0

    class Flaky:
        async def chunks(self) -> AsyncIterator[bytes]:
            nonlocal opened
            opened += 1
            if opened == 1:
                raise OSError("unplugged")
            yield WAKE
            await asyncio.Event().wait()

    engine = FakeEngine()
    detector, calls = _detector(Flaky(), engine)
    detector.start(lambda trace_id: calls.append(trace_id) or True)
    await _until(lambda: len(calls) == 1)
    await detector.aclose()
    assert opened == 2


# ---- the real engine -----------------------------------------------------------------------


@pytest.fixture(scope="module")
def noise_wavs(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    root = tmp_path_factory.mktemp("wake")
    rnd = random.Random(3)
    return {
        "quiet": _wav(root / "quiet.wav", _quiet(3.0)),
        "voice": _wav(root / "voice.wav", _quiet(0.5), _voice(2.0)),
        "noise": _wav(
            root / "noise.wav", [rnd.gauss(0, 3000) for _ in range(int(3 * SAMPLE_RATE))]
        ),
    }


def test_micro_wake_word_stays_quiet_on_audio_without_the_wake_word(
    noise_wavs: dict[str, Path],
) -> None:
    entry = load_catalogue().model["micro-hey-jarvis"]
    engine = build_engine(entry)
    try:
        assert isinstance(engine, MicroWakeWordEngine)
        assert engine.default_threshold == pytest.approx(0.97)
        for path in noise_wavs.values():
            scored = score_file(engine, path)
            assert len(scored.scores) >= 80  # 2.5-3 s in 30 ms chunks
            assert max(scored.scores) < engine.default_threshold
    finally:
        engine.close()


def test_only_the_micro_wake_word_runtime_has_an_engine() -> None:
    with pytest.raises(ValueError, match="no wake word engine"):
        build_engine(ModelEntry(roles=("wake_word",), runtime="hailo", source="x"))


# ---- config ------------------------------------------------------------------------------


def test_the_wake_word_is_off_by_default_and_switchable_from_env() -> None:
    config = load_config({})
    assert not config.wake_word.enabled and config.wake_word.threshold is None
    assert config.wake_model() == "micro-hey-jarvis"
    assert "wake_word" in load_catalogue().model[config.wake_model()].roles
    config = load_config({"JARVIS_WAKE_WORD": "on", "JARVIS_WAKE_THRESHOLD": "0.9"})
    assert config.wake_word.enabled and config.wake_word.threshold == 0.9
    with pytest.raises(ConfigError, match="threshold"):
        load_config({"JARVIS_WAKE_THRESHOLD": "1.5"})
    with pytest.raises(ConfigError, match="wake_word"):
        load_config({"JARVIS_MODEL_WAKE_WORD": "qwen2.5-1.5b"})


# ---- runtime -------------------------------------------------------------------------------


@pytest.fixture
def agent_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_STATE_DB", ":memory:")
    for role in ("LLM", "STT", "TTS", "HEAVY_LLM"):
        monkeypatch.setenv(f"JARVIS_{role}_BACKEND", "mock")


class WakeThenSpeech:
    """A mic: "Hey Jarvis" (one chunk the fake engine knows), then a spoken request."""

    def __init__(self, speech: Path) -> None:
        self._speech = WavMic(speech)

    async def chunks(self) -> AsyncIterator[bytes]:
        yield WAKE
        async for chunk in self._speech.chunks():
            yield chunk
        await asyncio.Event().wait()


async def test_the_runtime_wakes_and_hears_the_turn_on_one_stream(
    agent_env: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("JARVIS_WAKE_WORD", "on")
    engine = FakeEngine()
    monkeypatch.setattr(runtime_module, "wake_engine", lambda entry: engine)
    speech = _wav(tmp_path / "speech.wav", _quiet(0.3), _voice(1.2))
    runtime = await start_runtime(mic=WakeThenSpeech(speech))
    events: list[object] = []
    heard = asyncio.Event()

    def on_event(event: object) -> None:
        events.append(event)
        if isinstance(event, Transcript):
            heard.set()

    runtime.loop.subscribe(on_event)
    try:
        assert runtime.wake is not None
        async with asyncio.timeout(5):
            await heard.wait()
        assert runtime.wake.detections == 1
        listening = next(
            e for e in events if isinstance(e, StateChanged) and e.state is LoopState.LISTENING
        )
        transcript = next(e for e in events if isinstance(e, Transcript))
        assert listening.trace_id is not None and transcript.trace_id == listening.trace_id
        # The detector paused while the turn listened: it scored only the wake word chunk
        # and none of the speech the turn heard.
        assert engine.scored[0] == WAKE and len(engine.scored) < 10
    finally:
        await runtime.aclose()
    assert engine.closed


async def test_a_wake_word_model_that_fails_leaves_tap_to_talk_working(
    agent_env: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("JARVIS_WAKE_WORD", "on")

    def broken(entry: ModelEntry) -> FakeEngine:
        raise OSError("libtensorflowlite_c.so: cannot open shared object file")

    monkeypatch.setattr(runtime_module, "wake_engine", broken)
    speech = _wav(tmp_path / "speech.wav", _quiet(0.3), _voice(1.2))
    runtime = await start_runtime(mic=WavMic(speech))
    try:
        assert runtime.wake is None
        assert runtime.start_listening()
    finally:
        await runtime.aclose()


async def test_the_wake_word_is_off_without_config(agent_env: None, tmp_path: Path) -> None:
    runtime = await start_runtime(mic=ListMic([]))
    try:
        assert runtime.wake is None
    finally:
        await runtime.aclose()


# ---- the measurement tool --------------------------------------------------------------


def test_count_accepts_uses_the_cooldown() -> None:
    scores = [0.1, 0.99, 0.99, 0.1] + [0.1] * 70 + [0.95, 0.1]
    assert count_accepts(scores, 0.9, cooldown_s=2.0) == 2  # 2 s = 67 chunks
    assert count_accepts(scores, 0.97, cooldown_s=2.0) == 1
    assert count_accepts(scores, 0.9, cooldown_s=0.0) == 3


def test_the_report_has_misses_false_accepts_and_cpu() -> None:
    wake = [Scored(Path("a.wav"), [0.1, 0.98], 0.001), Scored(Path("b.wav"), [0.1, 0.85], 0.001)]
    hour = [0.0] * 120_000  # one hour of 30 ms chunks
    hour[10], hour[50_000] = 0.92, 0.99
    other = [Scored(Path("tv.wav"), hour, 36.0)]
    text = report(wake, other, (0.8, 0.9), configured=0.97, cooldown_s=2.0)
    rows = {line.split()[0]: line.split() for line in text.splitlines()[2:-1]}
    assert rows["0.80"][1:4] == ["0/2", "(0%)", "2"]
    assert rows["0.90"][1:4] == ["1/2", "(50%)", "2"]
    assert rows["0.97"][1:6] == ["1/2", "(50%)", "1", "1.00", "<-"]  # the configured one
    assert text.splitlines()[-1].startswith("CPU: 10.0 ms per second of audio (1.0% of one core)")


def test_score_file_feeds_30ms_chunks_from_a_fresh_state(tmp_path: Path) -> None:
    engine = FakeEngine()
    path = _wav(tmp_path / "x.wav", _quiet(0.3))
    scored = score_file(engine, path, tail=b"\x00" * 960)
    assert engine.resets == 1 and len(scored.scores) == 11
    assert all(len(chunk) == 960 for chunk in engine.scored)
