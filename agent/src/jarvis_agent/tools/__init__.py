"""Tools the LLM can call (#128, ADR 0018): the registry, the built-in tools and their config.

The voice loop offers ``ToolRegistry.specs()`` to the hot-path LLM when tool calling is on
for its model, and runs the calls it picks. ``TOOL_HINT`` is added to the system prompt then.
"""

from jarvis_agent.tools.builtin import BUILTIN, builtin_tools
from jarvis_agent.tools.config import ToolSettings
from jarvis_agent.tools.registry import Tool, ToolContext, ToolRegistry, ToolResult

TOOL_HINT = (
    "You can call tools. Call one only when the user asks for what it does; otherwise just "
    "answer. After a tool result, answer the user in one short sentence."
)

__all__ = [
    "BUILTIN",
    "TOOL_HINT",
    "Tool",
    "ToolContext",
    "ToolRegistry",
    "ToolResult",
    "ToolSettings",
    "builtin_tools",
]
