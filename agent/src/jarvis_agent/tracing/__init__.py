"""Turn tracing: latency spans on the OpenTelemetry data model (docs/logging.md "Tracing").

A finished span is one log record (logger ``span``) in the turn's trace, so it goes through
the non-blocking logging queue into the same daily file, budget and retention as the logs:

``[...] [span] [4bf92f35] stt  span_id=... parent_id=... start=... duration_ms=312.4 status=ok``

Use::

    from jarvis_agent import tracing

    with tracing.span("stt", model="whisper-small") as s:
        text = await stt.transcribe(audio)
        s.set(chars=len(text))

- The parent is the span open in the current context (asyncio tasks inherit it); the trace
  id is the turn's (``jarvis_agent.logs.current_trace_id()``). Outside a turn, or with
  tracing off (``[logging] tracing = false``), ``span`` yields a no-op span.
- ``Span.mark("first_token")`` records ``first_token_ms`` since the span started.
- An exception sets ``status=error`` and ``error.type``; a cancellation (barge-in) sets
  ``status=cancelled``. Both are re-raised.
- A span that ends somewhere else: ``s = start_span(...)`` then ``s.end()``; ``activate(s)``
  makes it the parent for work started from this context.
- Work in another task (the speech queue): keep ``current()`` and pass it as ``parent=``.
"""

import asyncio
import contextvars
import logging
import random
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Final

from jarvis_agent.logs.context import current_trace_id
from jarvis_agent.logs.format import ATTRIBUTES

__all__ = [
    "Span",
    "SpanContext",
    "activate",
    "configure",
    "current",
    "enabled",
    "reset",
    "span",
    "start_span",
]

_log = logging.getLogger("jarvis_agent.span")


@dataclass(frozen=True, slots=True)
class SpanContext:
    """What a child needs from its parent: the trace id (32 hex) and span id (16 hex)."""

    trace_id: str
    span_id: str


class _Current:
    """Sentinel: take the parent from the current context."""


CURRENT: Final = _Current()
_SPAN: contextvars.ContextVar[SpanContext | None] = contextvars.ContextVar(
    "jarvis_span", default=None
)
_enabled = True


def configure(*, enabled: bool) -> None:
    """Switch tracing on or off (``[logging] tracing``); off, every span is the no-op one."""
    global _enabled
    _enabled = enabled


def enabled() -> bool:
    return _enabled


def current() -> SpanContext | None:
    """The span open in this context, to pass as ``parent=`` to work in another task."""
    return _SPAN.get()


class Span:
    """One timed operation. Not thread-safe: use it from the task that started it."""

    __slots__ = ("_ended", "_start_ns", "_started", "attributes", "context", "name", "parent_id")

    def __init__(self, name: str, context: SpanContext | None, parent_id: str | None) -> None:
        self.name = name
        self.context = context
        self.parent_id = parent_id
        self.attributes: dict[str, Any] = {}
        self._start_ns = time.time_ns()
        self._started = time.perf_counter()
        self._ended = False

    @property
    def recording(self) -> bool:
        return self.context is not None

    def set(self, **attributes: Any) -> None:
        """Add attributes (dotted OTel keys via a dict: ``s.set(**{"gen_ai.system": x})``)."""
        if self.context is not None:
            self.attributes.update(attributes)

    def mark(self, name: str) -> None:
        """Record ``<name>_ms``: milliseconds since the span started (e.g. first token)."""
        if self.context is not None:
            self.attributes[f"{name}_ms"] = _ms(self._started)

    def fail(self, error: BaseException) -> None:
        if self.context is not None:
            cancelled = isinstance(error, asyncio.CancelledError)
            self.attributes["status"] = "cancelled" if cancelled else "error"
            if not cancelled:
                self.attributes["error.type"] = type(error).__name__

    def end(self) -> None:
        """Write the span (once; later calls do nothing)."""
        if self.context is None or self._ended:
            return
        self._ended = True
        duration_ms = _ms(self._started)
        attributes: dict[str, Any] = {"span_id": self.context.span_id}
        if self.parent_id:
            attributes["parent_id"] = self.parent_id
        attributes["start"] = _iso(self._start_ns)
        attributes["duration_ms"] = duration_ms
        attributes["status"] = self.attributes.pop("status", "ok")
        attributes.update(self.attributes)
        _log.info(self.name, extra={"trace_id": self.context.trace_id, ATTRIBUTES: attributes})


NOOP: Final = Span("noop", None, None)


def start_span(
    name: str, *, parent: SpanContext | _Current | None = CURRENT, **attributes: Any
) -> Span:
    """Start a span; the caller must ``end()`` it. ``parent``: ``CURRENT`` (default) = the
    span open in this context, ``None`` = a root span of the current trace, or a
    ``SpanContext`` (from ``current()``) whose trace it joins."""
    if not _enabled:
        return NOOP
    if isinstance(parent, _Current):
        trace_id = current_trace_id()
        parent = _SPAN.get()
        if parent is not None and parent.trace_id != trace_id:
            parent = None  # left over from another turn
    else:
        trace_id = parent.trace_id if parent is not None else current_trace_id()
    if trace_id is None:
        return NOOP
    context = SpanContext(trace_id, f"{random.getrandbits(64):016x}")
    started = Span(name, context, parent.span_id if parent is not None else None)
    started.attributes.update(attributes)
    return started


def activate(active: Span | None) -> contextvars.Token[SpanContext | None]:
    """Make ``active`` the parent of spans started from this context (``None`` clears)."""
    return _SPAN.set(active.context if active is not None else None)


def reset(token: contextvars.Token[SpanContext | None]) -> None:
    """Undo an ``activate``."""
    _SPAN.reset(token)


@contextmanager
def span(
    name: str, *, parent: SpanContext | _Current | None = CURRENT, **attributes: Any
) -> Iterator[Span]:
    """Time the block as a span, the parent of spans started inside it."""
    started = start_span(name, parent=parent, **attributes)
    if not started.recording:
        yield started
        return
    token = _SPAN.set(started.context)
    try:
        yield started
    except BaseException as exc:
        started.fail(exc)
        raise
    finally:
        _SPAN.reset(token)
        started.end()


def _ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)


def _iso(ns: int) -> str:
    """``2026-09-27T15:44:38.101234Z`` (UTC, microseconds)."""
    seconds, rest = divmod(ns, 1_000_000_000)
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(seconds)) + f".{rest // 1000:06d}Z"
