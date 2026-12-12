"""``MicSource``: the mic as the voice loop's ``AudioSource`` (tap to talk, #288).

``start_listening()`` is the one entry point: the app's ``listen`` message (#288) and the
wake word (#290) both call it. It reports ``Wake`` (a barge-in if Jarvis is speaking),
captures until the VAD finds the turn boundary, then reports the ``Utterance`` (a WAV for
STT), or ``Cancel`` if nobody spoke before the listen timeout. A press while already
listening is ignored.

The last turn heard is kept (``last_turn``: when it ended and, once the loop has
transcribed it, its transcript), so a re-press soon after a cut-off can continue it (#294).

Capture runs as its own task; the VAD is microseconds per 30 ms frame, so it runs inline.
TODO(#148): spans for capture (listening -> utterance) once turn tracing lands.
"""

import asyncio
import contextlib
import dataclasses
import io
import logging
import time
import wave
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass

from jarvis_agent.ears.config import ListenSettings
from jarvis_agent.ears.device import SAMPLE_RATE, SAMPLE_WIDTH, MicDevice
from jarvis_agent.ears.vad import FRAME_MS, Endpointer, EndReason, Vad, WebRtcVad
from jarvis_agent.logs import kv
from jarvis_agent.loop.events import LoopEvent, LoopState, StateChanged, Transcript
from jarvis_agent.loop.source import Cancel, SourceEvent, Utterance, Wake

log = logging.getLogger(__name__)

STALL_S = 2.0  # no audio from the device this long: it's gone, stop listening
FRAME_BYTES = SAMPLE_RATE * FRAME_MS // 1000 * SAMPLE_WIDTH


@dataclass(frozen=True)
class HeardTurn:
    """The last utterance the mic heard. ``ended_at``: ``time.monotonic()`` when the VAD
    ended it. ``transcript``: the loop's STT of it, None until then (or if it was empty)."""

    ended_at: float
    duration_ms: int
    reason: EndReason
    transcript: str | None = None


class MicSource:
    def __init__(
        self,
        device: MicDevice,
        settings: ListenSettings | None = None,
        *,
        vad: Callable[[], Vad] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._device = device
        self._settings = settings or ListenSettings()
        self._new_vad = vad or (lambda: WebRtcVad(self._settings.vad_aggressiveness, SAMPLE_RATE))
        self._clock = clock
        self._events: asyncio.Queue[SourceEvent | None] = asyncio.Queue()  # None = closed
        self._capture: asyncio.Task[None] | None = None
        self._closed = False
        self._awaiting_transcript = False
        self.last_turn: HeardTurn | None = None

    @property
    def listening(self) -> bool:
        return self._capture is not None

    def start_listening(self) -> bool:
        """Start a turn now (never blocks). False if already listening or closed."""
        if self._closed or self._capture is not None:
            return False
        self._awaiting_transcript = False
        self._events.put_nowait(Wake())
        self._capture = asyncio.create_task(self._listen(), name="mic-capture")
        return True

    async def events(self) -> AsyncIterator[SourceEvent]:
        while (event := await self._events.get()) is not None:
            yield event

    def on_loop_event(self, event: LoopEvent) -> None:
        """Subscribe this to the voice loop: it records the transcript of the turn just
        heard. Back to Idle without one means STT heard nothing (or the turn was cut)."""
        if not self._awaiting_transcript or self.last_turn is None:
            return
        if isinstance(event, Transcript):
            self.last_turn = dataclasses.replace(self.last_turn, transcript=event.text)
            self._awaiting_transcript = False
        elif isinstance(event, StateChanged) and event.state is LoopState.IDLE:
            self._awaiting_transcript = False

    async def aclose(self) -> None:
        self._closed = True
        capture, self._capture = self._capture, None
        if capture is not None:
            capture.cancel()
            await asyncio.gather(capture, return_exceptions=True)
        self._events.put_nowait(None)

    # ---- capture -----------------------------------------------------------------------

    async def _listen(self) -> None:
        started = self._clock()
        try:
            endpointer, reason = await self._capture_turn()
        except asyncio.CancelledError:
            raise
        except Exception:
            log.error("mic capture failed", exc_info=True)
            self._capture = None
            self._events.put_nowait(Cancel())
            return
        self._capture = None
        if reason is EndReason.NO_SPEECH:
            log.info("no speech heard", extra=kv(timeout_s=self._settings.listen_timeout_s))
            self._events.put_nowait(Cancel())
            return
        audio = endpointer.audio()
        duration_ms = len(audio) * 1000 // (SAMPLE_RATE * SAMPLE_WIDTH)
        self.last_turn = HeardTurn(self._clock(), duration_ms, reason)
        self._awaiting_transcript = True
        log.info(
            "utterance heard",
            extra=kv(
                duration_ms=duration_ms,
                listened_ms=round((self._clock() - started) * 1000),
                reason=reason.value,
            ),
        )
        self._events.put_nowait(Utterance(audio=to_wav(audio), audio_format="wav"))

    async def _capture_turn(self) -> tuple[Endpointer, EndReason]:
        settings = self._settings
        endpointer = Endpointer(
            end_silence_ms=settings.end_silence_ms,
            listen_timeout_ms=round(settings.listen_timeout_s * 1000),
            max_ms=round(settings.max_utterance_s * 1000),
        )
        vad = self._new_vad()  # fresh per turn: it adapts to the room from the first frame
        pending = bytearray()
        async with contextlib.aclosing(self._device.chunks()) as chunks:
            it = aiter(chunks)
            while True:
                try:
                    async with asyncio.timeout(STALL_S):
                        chunk = await anext(it)
                except StopAsyncIteration:  # the device ended (a file): end the turn here
                    reason = EndReason.SILENCE if endpointer.speech_started else None
                    return endpointer, reason or EndReason.NO_SPEECH
                except TimeoutError:
                    raise RuntimeError(f"no audio from the mic for {STALL_S} s") from None
                pending += chunk
                while len(pending) >= FRAME_BYTES:
                    frame = bytes(pending[:FRAME_BYTES])
                    del pending[:FRAME_BYTES]
                    if (reason := endpointer.push(frame, vad.is_speech(frame))) is not None:
                        return endpointer, reason


def to_wav(pcm: bytes) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(SAMPLE_WIDTH)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm)
    return buffer.getvalue()
