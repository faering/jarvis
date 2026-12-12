"""Where mic audio comes from: 16-bit mono PCM at ``SAMPLE_RATE``, in chunks of any size.

``SoundDeviceMic`` is the real mic (PortAudio via ``sounddevice``, which reaches ALSA and
PipeWire's ALSA plugin). PortAudio calls back on its own thread; the chunks cross into
asyncio through a bounded queue, so a slow consumer drops audio instead of blocking either
side. ``sounddevice`` is imported on first use: off-device (devcontainer, CI) there is no
PortAudio, and nothing needs it until listening starts.

``WavMic`` plays a WAV file instead: for tests and for trying the VAD on a recording.
"""

import asyncio
import contextlib
import logging
import wave
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Protocol

from jarvis_agent.logs import kv

log = logging.getLogger(__name__)

SAMPLE_RATE = 16_000  # what STT (Whisper) and the VAD want
SAMPLE_WIDTH = 2  # bytes: 16-bit signed little-endian
CHUNK_MS = 30
BACKLOG_CHUNKS = 100  # 3 s of audio waiting for the consumer before chunks are dropped


class MicDevice(Protocol):
    def chunks(self) -> AsyncIterator[bytes]:
        """Capture from now until the iterator is closed: 16-bit mono PCM chunks at
        ``SAMPLE_RATE``. Opening it may raise (no device, no PortAudio)."""
        ...


class SoundDeviceMic:
    """The system mic through PortAudio. ``device``: a name substring or an index (as
    text, from config); None = the default input."""

    def __init__(self, device: str | None = None, *, backlog: int = BACKLOG_CHUNKS) -> None:
        self._device: int | str | None = int(device) if device and device.isdigit() else device
        self._backlog = backlog

    async def chunks(self) -> AsyncIterator[bytes]:
        import sounddevice as sd  # PortAudio: Pi image only (see the module docstring)

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=self._backlog)
        dropped = 0

        def put(chunk: bytes) -> None:
            nonlocal dropped
            try:
                queue.put_nowait(chunk)
            except asyncio.QueueFull:
                dropped += 1

        def callback(indata: Any, frames: int, time: Any, status: Any) -> None:
            # PortAudio's thread: copy the buffer and hand it to the event loop.
            loop.call_soon_threadsafe(put, bytes(indata))

        def open_stream() -> Any:
            stream = sd.RawInputStream(
                samplerate=SAMPLE_RATE,
                blocksize=SAMPLE_RATE * CHUNK_MS // 1000,
                device=self._device,
                channels=1,
                dtype="int16",
                callback=callback,
            )
            stream.start()
            return stream

        stream = await asyncio.to_thread(open_stream)  # opening ALSA can take a moment
        try:
            while True:
                yield await queue.get()
        finally:
            with contextlib.suppress(Exception):
                stream.close()  # stops the callbacks first
            if dropped:
                log.warning("mic audio dropped", extra=kv(chunks=dropped))


class WavMic:
    """Plays a 16 kHz mono 16-bit WAV as if spoken, then ``trailing_s`` of silence (so the
    VAD sees the turn end). ``realtime``: pace the chunks like a mic; tests don't."""

    def __init__(self, path: Path, *, trailing_s: float = 2.0, realtime: bool = False) -> None:
        self._pcm = read_pcm(path)
        self._trailing = b"\x00" * (int(trailing_s * SAMPLE_RATE) * SAMPLE_WIDTH)
        self._realtime = realtime
        self.opened = 0  # how many times capture started

    async def chunks(self) -> AsyncIterator[bytes]:
        self.opened += 1
        size = SAMPLE_RATE * CHUNK_MS // 1000 * SAMPLE_WIDTH
        audio = self._pcm + self._trailing
        for start in range(0, len(audio), size):
            yield audio[start : start + size]
            await asyncio.sleep(CHUNK_MS / 1000 if self._realtime else 0)


def read_pcm(path: Path) -> bytes:
    """The frames of a WAV file, which must be 16 kHz mono 16-bit."""
    with wave.open(str(path), "rb") as wav:
        shape = (wav.getframerate(), wav.getnchannels(), wav.getsampwidth())
        if shape != (SAMPLE_RATE, 1, SAMPLE_WIDTH):
            raise ValueError(f"{path}: need {SAMPLE_RATE} Hz mono 16-bit, got {shape}")
        return wav.readframes(wav.getnframes())
