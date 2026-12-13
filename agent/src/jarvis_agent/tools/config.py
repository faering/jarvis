"""The ``[tools]`` config section (#128, ADR 0019): whether the hot-path LLM is offered tools.

``enabled``: ``auto`` follows the catalogue (``tools = true`` on the model assigned to
``[models] llm``), ``on`` / ``off`` override it, e.g. for an ad hoc ``JARVIS_LLM_MODEL``.
Env: ``JARVIS_TOOLS=auto|on|off``.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ToolSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: Literal["auto", "on", "off"] = "auto"
    # TODO(#361): max_rounds and timeout_s are starting values for two trivial tools; the
    # user expects them to be too low once Jarvis chains brain and MCP tools. Revisit there.
    max_rounds: int = Field(2, ge=1, le=5)
    """Model turns that may call tools; one more, without tools, must answer in words."""
    timeout_s: float = Field(3.0, gt=0, le=30)
    """Per tool call; a timeout goes back to the model as an error."""
