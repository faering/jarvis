"""The ``[logging]`` config section (docs/logging.md, "Agent configuration")."""

from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from jarvis_agent.logs.format import LEVEL_TEXT, parse_level


def _level_name(value: str) -> str:
    return LEVEL_TEXT[parse_level(value)]


class LogSettings(BaseModel):
    """``dir``: the log folder (None = stderr only). ``level``: the root level.
    ``levels``: per-logger overrides, keyed by the name in the line (``loop.voice``) or the
    full logger name (``uvicorn.access``). ``daily_cap_mb``: the per-day file cap (MiB).
    ``tracing``: write turn spans (``jarvis_agent.tracing``) as ``span`` records.
    ``budget_gb``: the folder budget (GiB). The budget watcher alerts at ``alert_pct`` of
    either, again only after usage drops below ``clear_pct``, checking every
    ``watch_interval_s`` seconds."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    dir: str | None = None
    level: str = "INFO"
    levels: dict[str, str] = {}
    daily_cap_mb: int = Field(default=500, gt=0)
    tracing: bool = True
    budget_gb: int = Field(default=20, gt=0)
    alert_pct: float = Field(default=80, gt=0, le=100)
    clear_pct: float = Field(default=70, gt=0, le=100)
    watch_interval_s: float = Field(default=60, gt=0)

    @field_validator("dir")
    @classmethod
    def _empty_is_unset(cls, value: str | None) -> str | None:
        return value.strip() or None if value is not None else None

    @field_validator("level")
    @classmethod
    def _known_level(cls, value: str) -> str:
        return _level_name(value)

    @field_validator("levels")
    @classmethod
    def _known_levels(cls, value: dict[str, str]) -> dict[str, str]:
        return {name: _level_name(level) for name, level in value.items()}

    @model_validator(mode="after")
    def _clear_below_alert(self) -> Self:
        if self.clear_pct >= self.alert_pct:
            raise ValueError("clear_pct must be below alert_pct")
        return self
