"""The ``[brain]`` config section: where the notes vault is (epic #343).

``dir``: a clone of ``jarvis-brain``; unset = no brain. ``voice``: whose words a captured
note holds (the vault's ``voice`` field). Env: ``JARVIS_BRAIN_DIR``.
"""

from pydantic import BaseModel, ConfigDict, Field


class BrainSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    dir: str | None = None
    voice: str = Field("mattias", pattern=r"^[a-z][a-z0-9-]*$")
