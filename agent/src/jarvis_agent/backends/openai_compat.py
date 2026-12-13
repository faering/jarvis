"""Backends for any server speaking the OpenAI HTTP API (Ollama, speaches, cloud, ...).

Each takes an ``httpx.AsyncClient`` whose ``base_url`` ends in ``/v1``; switching between
dev and Pi servers is only a matter of base URL and model name. Every failure surfaces as
``BackendError``.
"""

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from jarvis_agent.backends.base import BackendError, ChatMessage, ToolCall


class OpenAILLM:
    """``POST /chat/completions``, with SSE streaming for ``stream``."""

    def __init__(self, client: httpx.AsyncClient, model: str) -> None:
        self._client = client
        self._model = model

    @property
    def model(self) -> str:
        """The model name, for spans and logs."""
        return self._model

    async def chat(self, messages: list[ChatMessage]) -> str:
        body = {"model": self._model, "messages": messages}
        data = _json("llm", await _post("llm", self._client, "chat/completions", json=body))
        try:
            return _text("llm", data["choices"][0]["message"]["content"], data)
        except (KeyError, IndexError, TypeError) as exc:
            raise BackendError("llm", f"unexpected response shape: {data!r}") from exc

    async def stream(self, messages: list[ChatMessage]) -> AsyncIterator[str]:
        body = {"model": self._model, "messages": messages, "stream": True}
        try:
            async with self._client.stream("POST", "chat/completions", json=body) as response:
                await _raise_for_status("llm", response)
                async for line in response.aiter_lines():
                    event = _parse_sse_line(line)
                    if event is _DONE:
                        return
                    if isinstance(event, str):
                        yield event
        except httpx.TransportError as exc:
            raise BackendError("llm", f"request failed: {exc!r}") from exc
        # EOF without the [DONE] sentinel: the reply may be truncated, so don't pass it off
        # as complete.
        raise BackendError("llm", "stream ended without [DONE]")

    async def stream_turn(
        self, messages: list[ChatMessage], tools: list[dict[str, Any]]
    ) -> AsyncIterator[str | ToolCall]:
        """``stream`` with ``tools`` offered: text chunks as they come, then the tool calls,
        assembled from their deltas (OpenAI streams arguments in pieces, Ollama sends each
        call whole). The calls are yielded only after ``[DONE]``, so they are complete."""
        body: dict[str, Any] = {"model": self._model, "messages": messages, "stream": True}
        if tools:
            body["tools"] = tools
        calls = _ToolCallParts()
        try:
            async with self._client.stream("POST", "chat/completions", json=body) as response:
                await _raise_for_status("llm", response)
                async for line in response.aiter_lines():
                    delta = _parse_sse_delta(line)
                    if delta is _DONE:
                        for call in calls.finish():
                            yield call
                        return
                    if not isinstance(delta, dict):
                        continue
                    if (text := _delta_text(delta, line)) is not None:
                        yield text
                    calls.add(delta.get("tool_calls"), line)
        except httpx.TransportError as exc:
            raise BackendError("llm", f"request failed: {exc!r}") from exc
        raise BackendError("llm", "stream ended without [DONE]")


class OpenAISTT:
    """``POST /audio/transcriptions`` (multipart upload)."""

    def __init__(self, client: httpx.AsyncClient, model: str) -> None:
        self._client = client
        self._model = model

    @property
    def model(self) -> str:
        """The model name, for spans and logs."""
        return self._model

    async def transcribe(self, audio: bytes, *, audio_format: str = "wav") -> str:
        files = {"file": (f"audio.{audio_format}", audio, f"audio/{audio_format}")}
        form = {"model": self._model, "response_format": "json"}
        response = await _post("stt", self._client, "audio/transcriptions", files=files, data=form)
        data = _json("stt", response)
        try:
            return _text("stt", data["text"], data)
        except (KeyError, TypeError) as exc:
            raise BackendError("stt", f"unexpected response shape: {data!r}") from exc


class OpenAITTS:
    """``POST /audio/speech``; always requests WAV."""

    def __init__(self, client: httpx.AsyncClient, model: str, voice: str | None = None) -> None:
        self._client = client
        self._model = model
        self._voice = voice

    @property
    def model(self) -> str:
        """The model name, for spans and logs."""
        return self._model

    async def synthesize(self, text: str) -> bytes:
        body = {"model": self._model, "input": text, "response_format": "wav"}
        if self._voice:
            body["voice"] = self._voice
        response = await _post("tts", self._client, "audio/speech", json=body)
        return response.content


_DONE = object()


def _parse_sse_line(line: str) -> str | object | None:
    """One SSE line -> its text delta, ``_DONE`` at end of stream, or None to skip it."""
    delta = _parse_sse_delta(line)
    if not isinstance(delta, dict):
        return delta
    return _delta_text(delta, line)


def _parse_sse_delta(line: str) -> dict[str, Any] | object | None:
    """One SSE line -> its ``delta`` object, ``_DONE`` at end of stream, or None to skip."""
    if not line.startswith("data:"):
        return None  # blank separators, comments, other SSE fields
    payload = line.removeprefix("data:").strip()
    if payload == "[DONE]":
        return _DONE
    try:
        choices = json.loads(payload)["choices"]
        delta = choices[0]["delta"] if choices else None
    except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
        raise BackendError("llm", f"malformed stream event: {payload!r}") from exc
    if delta is not None and not isinstance(delta, dict):
        raise BackendError("llm", f"malformed stream event: {payload!r}")
    return delta


def _delta_text(delta: dict[str, Any], line: str) -> str | None:
    content = delta.get("content")
    if content is None or content == "":
        return None
    if not isinstance(content, str):
        raise BackendError("llm", f"malformed stream event: {line.removeprefix('data:').strip()!r}")
    return content


class _ToolCallParts:
    """Tool calls assembled from stream deltas: per ``index``, the ``id`` and ``name`` once
    and the ``arguments`` in pieces. A new ``id`` at a used index starts a new call (Ollama
    numbers each chunk's calls from 0)."""

    def __init__(self) -> None:
        self._calls: list[dict[str, Any]] = []
        self._at: dict[int, int] = {}  # stream index -> position in _calls

    def add(self, deltas: Any, line: str) -> None:
        if deltas is None:
            return
        if not isinstance(deltas, list) or not all(isinstance(d, dict) for d in deltas):
            raise BackendError("llm", f"malformed tool calls: {line!r}")
        for delta in deltas:
            index = delta.get("index", 0)
            call_id = delta.get("id") or None
            function = delta.get("function") or {}
            position = self._at.get(index)
            if position is None or call_id not in (None, self._calls[position]["id"]):
                if position is None or self._calls[position]["id"] is not None:
                    self._calls.append({"id": call_id, "name": None, "arguments": []})
                    position = self._at[index] = len(self._calls) - 1
            call = self._calls[position]
            call["id"] = call["id"] or call_id
            if name := function.get("name"):
                call["name"] = name
            arguments = function.get("arguments")
            if isinstance(arguments, str):
                call["arguments"].append(arguments)
            elif arguments is not None:  # some servers send an object rather than JSON text
                call["arguments"].append(json.dumps(arguments))

    def finish(self) -> list[ToolCall]:
        calls = []
        for number, call in enumerate(self._calls):
            if not call["name"]:
                raise BackendError("llm", f"tool call without a name: {call!r}")
            call_id = call["id"] or f"call_{number}"
            calls.append(ToolCall(call_id, call["name"], "".join(call["arguments"])))
        return calls


async def _post(role: str, client: httpx.AsyncClient, path: str, **kwargs: Any) -> httpx.Response:
    try:
        response = await client.post(path, **kwargs)
    except httpx.TransportError as exc:
        raise BackendError(role, f"request failed: {exc!r}") from exc
    await _raise_for_status(role, response)
    return response


async def _raise_for_status(role: str, response: httpx.Response) -> None:
    if response.is_success:
        return
    detail = (await response.aread()).decode(errors="replace")[:500]
    raise BackendError(
        role,
        f"HTTP {response.status_code} from {response.request.url}: {detail}",
        status_code=response.status_code,
    )


def _text(role: str, value: Any, data: Any) -> str:
    """A reply field must be a string (``null`` or other types break the role contract)."""
    if not isinstance(value, str):
        raise BackendError(role, f"unexpected response shape: {data!r}")
    return value


def _json(role: str, response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError as exc:
        raise BackendError(role, f"response is not JSON: {response.text[:200]!r}") from exc
