"""Role interfaces: what the agent needs from a model, independent of who serves it.

Each role is a ``typing.Protocol``, so any object with matching async methods is a backend
(OpenAI-compatible HTTP, mock, and later on-device ones). All calls are async and must not
block the hot path.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Literal, NotRequired, Protocol, TypedDict


class ChatMessage(TypedDict):
    """One chat turn, in the OpenAI chat-completions shape. Tool calling (#128) adds the
    assistant's ``tool_calls`` and the ``tool`` role carrying a result for ``tool_call_id``."""

    role: Literal["system", "user", "assistant", "tool"]
    content: str
    tool_calls: NotRequired[list[dict[str, Any]]]
    tool_call_id: NotRequired[str]


@dataclass(frozen=True)
class ToolCall:
    """One tool the model chose to call; ``arguments`` is the raw JSON text it wrote."""

    id: str
    name: str
    arguments: str

    def as_openai(self) -> dict[str, Any]:
        """The ``tool_calls`` entry of the assistant message that made this call."""
        function = {"name": self.name, "arguments": self.arguments}
        return {"id": self.id, "type": "function", "function": function}


class BackendError(Exception):
    """A backend call failed: unreachable server, HTTP error, or malformed response."""

    def __init__(self, role: str, message: str, status_code: int | None = None) -> None:
        super().__init__(f"{role} backend: {message}")
        self.role = role
        self.status_code = status_code


class LLM(Protocol):
    async def chat(self, messages: list[ChatMessage]) -> str:
        """Return the full assistant reply."""
        ...

    def stream(self, messages: list[ChatMessage]) -> AsyncIterator[str]:
        """Yield the assistant reply as text chunks, as they are generated."""
        ...


class ToolLLM(Protocol):
    """An LLM that can be offered tools (the OpenAI ``tools`` format, #128)."""

    def stream_turn(
        self, messages: list[ChatMessage], tools: list[dict[str, Any]]
    ) -> AsyncIterator[str | ToolCall]:
        """Yield the reply's text chunks as they are generated, then each complete
        ``ToolCall`` the model chose (none if it only answered). ``tools=[]``: offer none."""
        ...


class STT(Protocol):
    async def transcribe(self, audio: bytes, *, audio_format: str = "wav") -> str:
        """Return the text spoken in ``audio`` (encoded as ``audio_format``, e.g. wav)."""
        ...


class TTS(Protocol):
    async def synthesize(self, text: str) -> bytes:
        """Return ``text`` spoken, as WAV audio."""
        ...


@dataclass(frozen=True)
class Detection:
    """One object seen in a frame; ``box`` is (x, y, w, h), normalised to 0..1."""

    label: str
    score: float
    box: tuple[float, float, float, float]


class Vision(Protocol):
    """Stub interface: the real path (IMX500 / Hailo) is Pi-only (#35, #60)."""

    async def detect(self, frame: bytes) -> list[Detection]:
        """Return the objects detected in one camera frame."""
        ...
