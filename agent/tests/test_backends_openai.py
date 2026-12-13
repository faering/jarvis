"""OpenAI-compatible backends against httpx.MockTransport: request shape and parsing."""

import json
from collections.abc import Awaitable, Callable

import httpx
import pytest

from jarvis_agent.backends import BackendError, ChatMessage, ToolCall
from jarvis_agent.backends.openai_compat import OpenAILLM, OpenAISTT, OpenAITTS

pytestmark = pytest.mark.anyio

BASE_URL = "http://server:1234/v1"
MESSAGES: list[ChatMessage] = [{"role": "user", "content": "hi"}]
Handler = Callable[[httpx.Request], httpx.Response]


def _client(handler: Handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url=BASE_URL)


def _sse(*events: str) -> bytes:
    return "".join(f"data: {event}\n\n" for event in events).encode()


async def test_chat_request_and_reply() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": "hello"}}]})

    reply = await OpenAILLM(_client(handler), "qwen").chat(MESSAGES)

    assert reply == "hello"
    assert seen[0].method == "POST"
    assert seen[0].url == f"{BASE_URL}/chat/completions"
    assert json.loads(seen[0].content) == {"model": "qwen", "messages": MESSAGES}


async def test_stream_yields_deltas_until_done() -> None:
    seen: list[httpx.Request] = []
    body = _sse(
        '{"choices":[{"delta":{"role":"assistant"}}]}',
        '{"choices":[{"delta":{"content":"Hel"}}]}',
        '{"choices":[{"delta":{"content":"lo"}}]}',
        '{"choices":[]}',
        "[DONE]",
        '{"choices":[{"delta":{"content":"after done"}}]}',
    )

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b": keep-alive\n\n" + body)

    chunks = [chunk async for chunk in OpenAILLM(_client(handler), "qwen").stream(MESSAGES)]

    assert chunks == ["Hel", "lo"]
    assert json.loads(seen[0].content)["stream"] is True


async def test_stream_malformed_event_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_sse("not json"))

    with pytest.raises(BackendError, match="malformed stream event"):
        _ = [chunk async for chunk in OpenAILLM(_client(handler), "qwen").stream(MESSAGES)]


async def test_transcribe_sends_multipart() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"text": "hello there"})

    text = await OpenAISTT(_client(handler), "whisper").transcribe(b"RIFFdata")

    assert text == "hello there"
    request = seen[0]
    assert request.url == f"{BASE_URL}/audio/transcriptions"
    assert request.headers["content-type"].startswith("multipart/form-data")
    body = request.content
    assert b'name="model"\r\n\r\nwhisper' in body
    assert b'name="file"; filename="audio.wav"' in body
    assert b"Content-Type: audio/wav" in body
    assert b"RIFFdata" in body


async def test_synthesize_request_and_bytes() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b"RIFF-audio")

    audio = await OpenAITTS(_client(handler), "piper", voice="amy").synthesize("hi")

    assert audio == b"RIFF-audio"
    assert seen[0].url == f"{BASE_URL}/audio/speech"
    assert json.loads(seen[0].content) == {
        "model": "piper",
        "input": "hi",
        "response_format": "wav",
        "voice": "amy",
    }


async def test_synthesize_omits_unset_voice() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b"")

    await OpenAITTS(_client(handler), "piper").synthesize("hi")

    assert "voice" not in json.loads(seen[0].content)


def _error(request: httpx.Request) -> httpx.Response:
    return httpx.Response(404, text="model not found")


def _unreachable(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("connection refused", request=request)


def _calls(handler: Handler) -> dict[str, Callable[[], Awaitable[object]]]:
    client = _client(handler)
    return {
        "chat": lambda: OpenAILLM(client, "m").chat(MESSAGES),
        "transcribe": lambda: OpenAISTT(client, "m").transcribe(b""),
        "synthesize": lambda: OpenAITTS(client, "m").synthesize("x"),
    }


@pytest.mark.parametrize("call", ["chat", "transcribe", "synthesize"])
async def test_http_error_raises_backend_error(call: str) -> None:
    with pytest.raises(BackendError, match="HTTP 404.*model not found") as info:
        await _calls(_error)[call]()
    assert info.value.status_code == 404


@pytest.mark.parametrize("call", ["chat", "transcribe", "synthesize"])
async def test_unreachable_server_raises_backend_error(call: str) -> None:
    with pytest.raises(BackendError, match="request failed"):
        await _calls(_unreachable)[call]()


@pytest.mark.parametrize("handler", [_error, _unreachable])
async def test_stream_errors_raise_backend_error(handler: Handler) -> None:
    with pytest.raises(BackendError):
        _ = [chunk async for chunk in OpenAILLM(_client(handler), "m").stream(MESSAGES)]


async def test_unexpected_response_shape_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": []})

    with pytest.raises(BackendError, match="unexpected response shape"):
        await OpenAILLM(_client(handler), "m").chat(MESSAGES)


@pytest.mark.parametrize("content", [None, 42, ["a"]])
async def test_chat_non_string_content_raises(content: object) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    with pytest.raises(BackendError, match="unexpected response shape"):
        await OpenAILLM(_client(handler), "qwen").chat(MESSAGES)


async def test_transcribe_non_string_text_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"text": None})

    with pytest.raises(BackendError, match="unexpected response shape"):
        await OpenAISTT(_client(handler), "whisper").transcribe(b"RIFF")


async def test_stream_without_done_raises_after_partial_output() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_sse('{"choices":[{"delta":{"content":"Hel"}}]}'))

    chunks: list[str] = []
    with pytest.raises(BackendError, match=r"without \[DONE\]"):
        async for chunk in OpenAILLM(_client(handler), "qwen").stream(MESSAGES):
            chunks.append(chunk)
    assert chunks == ["Hel"]


async def test_stream_non_string_delta_raises() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_sse('{"choices":[{"delta":{"content":42}}]}'))

    with pytest.raises(BackendError, match="malformed stream event"):
        _ = [chunk async for chunk in OpenAILLM(_client(handler), "qwen").stream(MESSAGES)]


# ---- tool calling (#128) -------------------------------------------------------------------

TOOLS = [{"type": "function", "function": {"name": "current_time", "parameters": {}}}]


def _event(**delta: object) -> str:
    return json.dumps({"choices": [{"delta": delta}]})


async def _turn(body: bytes, tools: list | None = None, seen: list | None = None) -> list:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(json.loads(request.content))
        return httpx.Response(200, content=body)

    llm = OpenAILLM(_client(handler), "qwen")
    return [chunk async for chunk in llm.stream_turn(MESSAGES, TOOLS if tools is None else tools)]


async def test_stream_turn_assembles_openai_style_partial_tool_calls() -> None:
    seen: list = []
    body = _sse(
        _event(content="One moment."),
        _event(tool_calls=[{"index": 0, "id": "call_a", "function": {"name": "note"}}]),
        _event(tool_calls=[{"index": 0, "function": {"arguments": '{"ti'}}]),
        _event(tool_calls=[{"index": 0, "function": {"arguments": 'tle": 1}'}}]),
        _event(tool_calls=[{"index": 1, "id": "call_b", "function": {"name": "current_time"}}]),
        '{"choices":[{"delta":{},"finish_reason":"tool_calls"}]}',
        "[DONE]",
    )

    chunks = await _turn(body, seen=seen)

    assert chunks == [
        "One moment.",
        ToolCall("call_a", "note", '{"title": 1}'),
        ToolCall("call_b", "current_time", ""),
    ]
    assert seen[0]["tools"] == TOOLS and seen[0]["stream"] is True


async def test_stream_turn_takes_ollama_style_whole_calls() -> None:
    # Ollama sends each call whole, numbering each chunk's calls from 0.
    def whole(call_id: str, name: str) -> str:
        function = {"name": name, "arguments": "{}"}
        call = {"id": call_id, "index": 0, "type": "function", "function": function}
        return _event(content="", tool_calls=[call])

    body = _sse(whole("call_1", "current_time"), whole("call_2", "minimize_window"), "[DONE]")

    assert await _turn(body) == [
        ToolCall("call_1", "current_time", "{}"),
        ToolCall("call_2", "minimize_window", "{}"),
    ]


async def test_stream_turn_without_tools_sends_none_and_streams_text() -> None:
    seen: list = []
    body = _sse(_event(content="hi"), "[DONE]")
    assert await _turn(body, tools=[], seen=seen) == ["hi"]
    assert "tools" not in seen[0]


@pytest.mark.parametrize(
    "event",
    [
        _event(tool_calls={"index": 0}),
        _event(tool_calls=[{"index": 0, "id": "x", "function": {}}]),  # no name
        '{"choices":[{"delta":"text"}]}',
    ],
)
async def test_stream_turn_malformed_tool_calls_raise(event: str) -> None:
    with pytest.raises(BackendError):
        await _turn(_sse(event, "[DONE]"))


async def test_stream_turn_http_error_keeps_the_status() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": "model does not support tools"})

    llm = OpenAILLM(_client(handler), "gemma")
    with pytest.raises(BackendError) as raised:
        _ = [chunk async for chunk in llm.stream_turn(MESSAGES, TOOLS)]
    assert raised.value.status_code == 400
