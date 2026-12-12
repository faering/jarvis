"""The ``[listening]`` config section (ADR 0007): how the mic turn starts and ends.

``end_silence_ms`` is the one to tune on the Pi: too short cuts a pause mid-sentence (a
re-press continues the turn, #294), too long makes every reply wait.
"""

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ListenSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    end_silence_ms: int = Field(800, ge=150, le=5000)
    """Silence after speech that ends the turn (the turn boundary)."""
    listen_timeout_s: float = Field(8.0, gt=0, le=60)
    """No speech this long after listening starts: ``Cancel``, back to Idle."""
    max_utterance_s: float = Field(30.0, gt=0, le=120)
    """A turn longer than this ends anyway (a noisy room that never goes quiet)."""
    vad_aggressiveness: int = Field(3, ge=0, le=3)
    """WebRTC VAD mode: 0 = least, 3 = most eager to call a frame non-speech."""
    continue_window_s: float = Field(6.0, ge=0, le=60)
    """A press this soon after a turn ended, while its reply is routed or spoken, continues
    that turn (#294): the reply is dropped and the next utterance is joined to it. 0 = off."""
    mic_device: str | None = None
    """PortAudio input device (name substring or index); None = the system default."""

    @model_validator(mode="after")
    def _fits(self) -> ListenSettings:
        if self.end_silence_ms / 1000 >= self.max_utterance_s:
            raise ValueError("end_silence_ms must be shorter than max_utterance_s")
        return self
