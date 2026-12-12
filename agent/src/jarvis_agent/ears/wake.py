"""The wake word (#290, ADR 0017): listen for "Hey Jarvis" all the time, start a turn on it.

``WakeWordDetector`` reads the shared mic stream (``SharedMic``, the same one a tap-to-talk
turn reads) and scores every chunk with a ``WakeEngine``. Above the threshold it calls
``on_wake`` (``Runtime.start_listening``, the tap-to-talk entry) inside a ``wake`` span whose
trace the turn continues. While a turn is listening it pauses (no inference) and resets the
engine afterwards, so the end of one "Hey Jarvis" can't trigger the next turn.

Inference runs on one worker thread, never on the event loop. A mic that fails is retried
every ``RETRY_S``; tap to talk keeps working without the detector.

``MicroWakeWordEngine`` is microWakeWord through ``pymicro-wakeword`` (imported on first use).
"""

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Protocol

from jarvis_agent import tracing
from jarvis_agent.ears.config import WakeWordSettings
from jarvis_agent.ears.device import MicDevice
from jarvis_agent.logs import current_trace_id, kv, traced
from jarvis_agent.models.catalogue import ModelEntry

log = logging.getLogger(__name__)

RETRY_S = 5.0  # the mic failed (unplugged): try again this often
RUNTIME = "micro_wake_word"  # the catalogue runtime this module runs

type OnWake = Callable[[str | None], bool]
"""Start a listening turn under this trace id; False if it didn't (already listening)."""


class WakeEngine(Protocol):
    name: str
    default_threshold: float
    """The model's own cutoff, used when ``[wake_word] threshold`` is unset."""

    def score(self, pcm: bytes) -> float:
        """The highest wake word score (0-1) in this 16 kHz mono 16-bit audio. Audio is fed
        in order: the engine keeps state from one call to the next."""
        ...

    def reset(self) -> None:
        """Forget the audio heard so far (after a pause)."""
        ...

    def close(self) -> None: ...


class MicroWakeWordEngine:
    """microWakeWord (TFLite Micro, streaming). ``source``: a model bundled with
    pymicro-wakeword (``hey_jarvis``) or the path to a custom model's ``.json`` manifest."""

    def __init__(self, source: str) -> None:
        from pymicro_wakeword import MicroWakeWord, MicroWakeWordFeatures, Model

        if source.endswith(".json"):
            self._model = MicroWakeWord.from_config(Path(source))
        else:
            self._model = MicroWakeWord.from_builtin(Model(source))
        self._features = MicroWakeWordFeatures()
        self.name = source
        self.default_threshold: float = self._model.probability_cutoff

    def score(self, pcm: bytes) -> float:
        best = 0.0
        for features in self._features.process_streaming(pcm):
            probability = self._model.process_streaming_prob(features)
            if probability is not None and probability > best:
                best = probability
        return best

    def reset(self) -> None:
        self._features.reset()
        self._model.reset()

    def close(self) -> None:
        self._model.close()


def build_engine(entry: ModelEntry) -> WakeEngine:
    """The engine for a catalogue ``wake_word`` model. Raises if it can't be loaded."""
    if entry.runtime != RUNTIME:
        raise ValueError(f"no wake word engine for runtime {entry.runtime!r} (only {RUNTIME!r})")
    return MicroWakeWordEngine(entry.source)


class WakeWordDetector:
    def __init__(
        self,
        mic: MicDevice,
        engine: WakeEngine,
        settings: WakeWordSettings,
        *,
        paused: Callable[[], bool],
        model: str | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """``mic``: the shared stream. ``paused``: true while a turn is listening.
        ``model``: the catalogue id, for the span and logs."""
        self._mic = mic
        self._engine = engine
        self._settings = settings
        self._paused = paused
        self._model = model or engine.name
        self._clock = clock
        self.threshold = settings.threshold or engine.default_threshold
        self.detections = 0
        self.last_score: float | None = None  # of the last detection
        self._quiet_until = 0.0
        self._task: asyncio.Task[None] | None = None

    def start(self, on_wake: OnWake) -> None:
        self._task = asyncio.create_task(self._run(on_wake), name="wake-word")
        log.info(
            "wake word listening",
            extra=kv(
                model=self._model, threshold=self.threshold, cooldown_s=self._settings.cooldown_s
            ),
        )

    async def aclose(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._engine.close()

    async def _run(self, on_wake: OnWake) -> None:
        # One worker: the engine is stateful and not thread-safe; it never blocks the loop.
        executor = ThreadPoolExecutor(1, thread_name_prefix="wake-word")
        try:
            while True:
                try:
                    await self._listen(on_wake, executor)
                    log.info("wake word stopped: the mic stream ended")
                    return
                except Exception:
                    log.error("wake word mic failed, retrying", exc_info=True)
                await asyncio.sleep(RETRY_S)
        finally:
            await asyncio.to_thread(executor.shutdown)  # let a running inference finish

    async def _listen(self, on_wake: OnWake, executor: ThreadPoolExecutor) -> None:
        loop = asyncio.get_running_loop()
        stale = False  # the engine heard audio we skipped since: reset it first
        async with contextlib.aclosing(self._mic.chunks()) as chunks:
            async for chunk in chunks:
                if self._paused():
                    stale = True
                    continue
                if stale:
                    await loop.run_in_executor(executor, self._engine.reset)
                    stale = False
                score = await loop.run_in_executor(executor, self._engine.score, chunk)
                if score <= self.threshold or self._clock() < self._quiet_until:
                    continue
                self._quiet_until = self._clock() + self._settings.cooldown_s
                self._wake(score, on_wake)
                stale = True  # the wake word is still in the engine's window

    def _wake(self, score: float, on_wake: OnWake) -> None:
        self.detections += 1
        self.last_score = score
        with (
            traced(),
            tracing.span(
                "wake", model=self._model, score=round(score, 3), threshold=self.threshold
            ) as span,
        ):
            started = on_wake(current_trace_id())
            span.set(started=started)
            log.info("wake word heard", extra=kv(score=round(score, 3), started=started))
