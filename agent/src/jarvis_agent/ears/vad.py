"""Voice activity detection: which frames are speech, and where the turn ends.

``Vad`` classifies one frame; ``WebRtcVad`` is the WebRTC detector (tiny, native, no model
runtime). ``Endpointer`` turns those per-frame calls into the turn: smoothed over a window,
because a single frame is often wrong (the detector needs a moment to learn the room's
noise, and a breath can read as speech).

- **start**: ``START_RATIO`` of the last ``START_WINDOW_MS`` voiced. That window, plus
  ``PRE_ROLL_MS`` before it, is kept, so the first syllable isn't clipped.
- **end** (the turn boundary): ``end_silence_ms`` since the last speech, with at most
  ``END_RATIO`` of it voiced (blips); that trailing silence is trimmed to ``TAIL_MS``.
- **max length**: ends the turn anyway; **no speech** within the listen timeout: nothing.
"""

import collections
from enum import StrEnum
from typing import Protocol

FRAME_MS = 30  # WebRTC VAD takes 10, 20 or 30 ms frames
START_WINDOW_MS = 300
START_RATIO = 0.8
END_RATIO = 0.1
PRE_ROLL_MS = 300
TAIL_MS = 300


class Vad(Protocol):
    def is_speech(self, frame: bytes) -> bool:
        """Whether one ``FRAME_MS`` frame of 16-bit mono PCM is speech."""
        ...


class WebRtcVad:
    def __init__(self, aggressiveness: int, sample_rate: int) -> None:
        import webrtcvad  # the webrtcvad-wheels package

        self._vad = webrtcvad.Vad(aggressiveness)
        self._rate = sample_rate

    def is_speech(self, frame: bytes) -> bool:
        return self._vad.is_speech(frame, self._rate)


class EndReason(StrEnum):
    SILENCE = "silence"  # the turn boundary
    MAX_LENGTH = "max_length"
    NO_SPEECH = "no_speech"


class Endpointer:
    """Feed every frame with the VAD's verdict; ``push`` returns why the turn ended, once
    it has. Time is counted in audio frames, so it's exact and needs no clock."""

    def __init__(self, *, end_silence_ms: int, listen_timeout_ms: int, max_ms: int) -> None:
        self._start_window = _frames(START_WINDOW_MS)
        self._end_window = _frames(end_silence_ms)
        self._timeout = _frames(listen_timeout_ms)
        self._max = _frames(max_ms)
        self._tail = _frames(TAIL_MS)
        self._before: collections.deque[tuple[bytes, bool]] = collections.deque(
            maxlen=self._start_window + _frames(PRE_ROLL_MS)
        )
        self._recent: collections.deque[bool] = collections.deque(maxlen=self._end_window)
        self._frames: list[bytes] = []
        self._heard = 0  # frames pushed
        self.speech_started = False

    def push(self, frame: bytes, voiced: bool) -> EndReason | None:
        self._heard += 1
        if not self.speech_started:
            self._before.append((frame, voiced))
            window = list(self._before)[-self._start_window :]
            if (
                len(window) == self._start_window
                and sum(v for _, v in window) >= START_RATIO * self._start_window
            ):
                self.speech_started = True
                self._frames = [f for f, _ in self._before]
                self._recent.extend(v for _, v in window)
            elif self._heard >= self._timeout:
                return EndReason.NO_SPEECH
            return None
        self._frames.append(frame)
        self._recent.append(voiced)
        if (
            len(self._recent) == self._end_window
            and not self._recent[0]  # the whole window is after the speech
            and sum(self._recent) <= END_RATIO * self._end_window
        ):
            drop = max(0, self._end_window - self._tail)
            self._frames = self._frames[: len(self._frames) - drop]
            return EndReason.SILENCE
        if len(self._frames) >= self._max:
            return EndReason.MAX_LENGTH
        return None

    def audio(self) -> bytes:
        """The utterance: pre-roll, speech, a short tail of silence."""
        return b"".join(self._frames)


def _frames(ms: float) -> int:
    return max(1, round(ms / FRAME_MS))
