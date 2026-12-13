"""Jarvis's own tools: harmless ones first (#128). MCP-discovered tools (#68) will register
into the same ``ToolRegistry``.

- ``current_time``: the local date, time and weekday.
- ``read_logs``: a summary of Jarvis's own recent logs (``tools.logs``, #127); sensitive.
- ``minimize_window``: asks the app to minimize its window, through the existing
  ``window.minimize`` command (ADR 0013): the closed command list stays the gate.
- ``show_presence``: asks the app to show one of its presence screens (``presence.show``,
  #144). Offered only once an app announced its screens, with their ids as the choices.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from jarvis_agent.commands import AppCommand
from jarvis_agent.tools.logs import READ_LOGS
from jarvis_agent.tools.registry import Tool, ToolContext, ToolRegistry


class NoParams(BaseModel):
    # A tool without parameters. No docstring: pydantic would send it as a description.
    model_config = ConfigDict(extra="forbid")


async def current_time(_: NoParams, context: ToolContext) -> str:
    now = context.now()
    offset = now.strftime("%z")
    offset = f"UTC{offset[:3]}:{offset[3:]}" if offset else "local time"
    return f"{now:%A %d %B %Y, %H:%M} ({now.tzname() or offset}, {offset})"


async def minimize_window(_: NoParams, context: ToolContext) -> str:
    context.send_command(AppCommand.WINDOW_MINIMIZE)
    return "The app was asked to minimize its window; the desktop shows."


class ScreenParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    screen: str = Field(description="The screen's id.")


def _has_screens(context: ToolContext) -> bool:
    return context.screens is not None


def _screen_choices(context: ToolContext) -> dict[str, tuple[str, ...]]:
    return {"screen": context.screens.available if context.screens is not None else ()}


async def show_presence(params: ScreenParams, context: ToolContext) -> str:
    available = context.screens.available if context.screens is not None else ()
    if params.screen not in available:
        known = ", ".join(available) or "none"
        return f"error: no screen {params.screen!r} (screens: {known})"
    context.send_command(AppCommand.PRESENCE_SHOW, screen=params.screen)
    return f"The app was asked to show the {params.screen} screen."


BUILTIN: tuple[Tool[Any], ...] = (
    Tool(
        "current_time",
        "Get the current local date, time and weekday.",
        NoParams,
        current_time,
    ),
    READ_LOGS,
    Tool(
        "minimize_window",
        "Minimize Jarvis's window to show the desktop. Only when the user asks for it.",
        NoParams,
        minimize_window,
    ),
    Tool(
        "show_presence",
        "Switch the screen Jarvis shows while idle (its presence). Only when the user asks.",
        ScreenParams,
        show_presence,
        available=_has_screens,
        choices=_screen_choices,
    ),
)


def builtin_tools(**settings: Any) -> ToolRegistry:
    """A registry of the built-in tools; ``settings``: ``timeout_s``, ``max_result_chars``."""
    return ToolRegistry.of(BUILTIN, **settings)
