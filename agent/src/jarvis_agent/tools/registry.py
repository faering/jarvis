"""The tool registry: what the LLM may call, in the OpenAI ``tools`` format (#128, ADR 0019).

A ``Tool`` has a name, a description, typed parameters (a pydantic model: its JSON schema is
what the model sees, and the model's arguments are validated against it) and an async
handler. ``ToolRegistry.run()`` executes one call and never raises for the tool's sake:
an unknown tool, bad arguments, a refusal, a timeout or a failure becomes a short error
text the model reads in the next round. Each call is a ``tool`` span and one log line.

Handlers must be async and must not block: they run in the voice loop's turn task, under a
timeout. Their output is untrusted data (#69): it only ever goes back to the model as a
``tool`` message, cut to ``max_result_chars``, never into the system prompt.
"""

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ValidationError

from jarvis_agent import tracing
from jarvis_agent.backends import ToolCall
from jarvis_agent.commands import AppCommand
from jarvis_agent.logs import TRACE, kv

log = logging.getLogger(__name__)

# A hot-path tool answers at once; slow ones belong off the hot path. TODO(#361): a starting
# value, to revisit as tools grow.
DEFAULT_TIMEOUT_S = 3.0
MAX_RESULT_CHARS = 2_000  # a 1-4B model's context is small
NAME = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")  # what the OpenAI API accepts as a function name


def _local_now() -> datetime:
    return datetime.now().astimezone()


@dataclass(frozen=True)
class ToolContext:
    """What a handler may use besides its arguments. ``send_command`` asks the app to run
    one command from the closed list (ADR 0013): the gate stays the app's."""

    send_command: Callable[[AppCommand], None] = lambda _: None
    now: Callable[[], datetime] = _local_now


@dataclass(frozen=True)
class Tool[P: BaseModel]:
    """``sensitive``: needs the user's confirmation before it runs (refused until that flow
    exists). ``timeout_s``: None = the registry's default."""

    name: str
    description: str
    params: type[P]
    handler: Callable[[P, ToolContext], Awaitable[str]]
    sensitive: bool = False
    timeout_s: float | None = None

    def __post_init__(self) -> None:
        if not NAME.match(self.name):
            raise ValueError(f"tool name {self.name!r} must match {NAME.pattern}")

    def spec(self) -> dict[str, Any]:
        """The entry for the request's ``tools`` list."""
        function = {
            "name": self.name,
            "description": self.description,
            "parameters": _schema(self.params),
        }
        return {"type": "function", "function": function}

    def parse(self, arguments: str) -> P:
        """The model's JSON arguments, validated (``ValidationError`` if they don't fit)."""
        return self.params.model_validate_json(arguments.strip() or "{}")


@dataclass(frozen=True)
class ToolResult:
    """``outcome``: ok, unknown, invalid_arguments, refused, timeout or error."""

    call: ToolCall
    content: str
    outcome: str = "ok"

    @property
    def ok(self) -> bool:
        return self.outcome == "ok"


@dataclass
class ToolRegistry:
    tools: dict[str, Tool[Any]] = field(default_factory=dict)
    timeout_s: float = DEFAULT_TIMEOUT_S
    max_result_chars: int = MAX_RESULT_CHARS

    @classmethod
    def of(cls, tools: Iterable[Tool[Any]], **settings: Any) -> ToolRegistry:
        registry = cls(**settings)
        for tool in tools:
            registry.register(tool)
        return registry

    def register(self, tool: Tool[Any]) -> None:
        if tool.name in self.tools:
            raise ValueError(f"tool {tool.name!r} is already registered")
        self.tools[tool.name] = tool

    @property
    def names(self) -> list[str]:
        return sorted(self.tools)

    def specs(self) -> list[dict[str, Any]]:
        return [tool.spec() for tool in self.tools.values()]

    async def run(self, call: ToolCall, context: ToolContext) -> ToolResult:
        """Run one call; every failure comes back as an error result for the model."""
        started = time.monotonic()
        with tracing.span("tool", tool=call.name) as span:
            result = await self._run(call, context)
            span.set(outcome=result.outcome, chars=len(result.content))
            if not result.ok:
                span.set(status="error", **{"error.type": result.outcome})
        duration_ms = round((time.monotonic() - started) * 1000)
        log.info("tool call", extra=kv(tool=call.name, outcome=result.outcome, ms=duration_ms))
        log.log(TRACE, "tool call text", extra=kv(arguments=call.arguments, result=result.content))
        return result

    async def _run(self, call: ToolCall, context: ToolContext) -> ToolResult:
        tool = self.tools.get(call.name)
        if tool is None:
            known = ", ".join(self.names) or "none"
            return ToolResult(call, f"error: no tool {call.name!r} (tools: {known})", "unknown")
        try:
            params = tool.parse(call.arguments)
        except ValidationError as exc:
            problems = "; ".join(_problem(error) for error in exc.errors())
            return ToolResult(call, f"error: invalid arguments: {problems}", "invalid_arguments")
        if tool.sensitive:  # the confirmation flow (spoken or on screen) comes later (#128)
            text = "error: this needs the user's confirmation, which isn't possible yet"
            return ToolResult(call, text, "refused")
        timeout = tool.timeout_s if tool.timeout_s is not None else self.timeout_s
        try:
            async with asyncio.timeout(timeout):
                content = await tool.handler(params, context)
        except TimeoutError:
            return ToolResult(call, f"error: no answer within {timeout:g}s", "timeout")
        except Exception as exc:
            log.warning("tool failed", exc_info=True, extra=kv(tool=call.name))
            return ToolResult(call, f"error: the tool failed ({type(exc).__name__})", "error")
        return ToolResult(call, _cut(str(content), self.max_result_chars))


def _schema(params: type[BaseModel]) -> dict[str, Any]:
    """The JSON schema without pydantic's ``title`` keys (prompt tokens a small model pays
    for on every turn)."""
    return _untitled(params.model_json_schema())


def _untitled(node: Any) -> Any:
    if isinstance(node, dict):
        # A string "title" is pydantic's label; a parameter named title is a dict.
        return {k: _untitled(v) for k, v in node.items() if k != "title" or not isinstance(v, str)}
    if isinstance(node, list):
        return [_untitled(v) for v in node]
    return node


def _problem(error: Any) -> str:
    where = ".".join(str(part) for part in error.get("loc", ())) or "arguments"
    return f"{where}: {error.get('msg', 'invalid')}"


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"
