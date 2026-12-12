"""Runtime wiring: FastAPI lifespan startup/shutdown and the voice loop over WebSocket."""

import asyncio
import re
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession

from jarvis_agent import protocol
from jarvis_agent.loop import LoopState, ReplyText, VoiceLoop, Wake
from jarvis_agent.main import _event, _listen, app
from jarvis_agent.runtime import Runtime
from jarvis_agent.store import StoreError


@pytest.fixture
def agent_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Mock backends and an in-memory store: no model servers, no /data, no mic."""
    monkeypatch.setenv("JARVIS_STATE_DB", ":memory:")
    monkeypatch.setenv("JARVIS_HW_MIC", "off")
    for role in ("LLM", "STT", "TTS", "HEAVY_LLM"):
        monkeypatch.setenv(f"JARVIS_{role}_BACKEND", "mock")


@pytest.fixture
def client(agent_env: None) -> Iterator[TestClient]:
    """The app with its lifespan running."""
    with TestClient(app) as client:
        yield client


@pytest.fixture
def ws(client: TestClient) -> Iterator[WebSocketTestSession]:
    with client.websocket_connect("/ws") as session:
        assert session.receive_json()["type"] == "hello"
        # Then the loop's current state, so a new client doesn't wait for the next change.
        assert session.receive_json() == {
            "v": 0,
            "type": "state",
            "id": None,
            "payload": {"state": "idle"},
        }
        yield session


def _frames_until_idle(ws: WebSocketTestSession) -> list[dict[str, Any]]:
    """The turn's frames; all carry the turn's one trace id, which is then removed."""
    frames = []
    while True:
        frames.append(ws.receive_json())
        if frames[-1]["type"] == "state" and frames[-1]["payload"]["state"] == "idle":
            if any(f["type"] == "reply" and f["payload"]["done"] for f in frames):
                break
    trace_ids = {f["payload"].pop("trace_id", None) for f in frames}
    assert len(trace_ids) == 1 and re.fullmatch(r"[0-9a-f]{32}", str(*trace_ids)), trace_ids
    return frames


def test_lifespan_starts_and_stops_the_runtime(agent_env: None) -> None:
    with TestClient(app) as client:
        runtime: Runtime = app.state.runtime
        assert runtime.loop.state is LoopState.IDLE
        assert client.get("/health").json() == {"status": "ok"}

    assert not hasattr(app.state, "runtime")
    with pytest.raises(StoreError):
        asyncio.run(runtime.state.memory.recent())


def test_say_streams_transcript_reply_and_state(ws: WebSocketTestSession) -> None:
    ws.send_json({"v": 0, "type": "say", "id": "1", "payload": {"text": "hello"}})
    frames = [(f["type"], f["payload"]) for f in _frames_until_idle(ws)]

    assert frames == [
        ("state", {"state": "listening"}),
        ("state", {"state": "routing"}),
        ("transcript", {"text": "hello"}),
        ("state", {"state": "speaking"}),
        ("reply", {"delta": "mock ", "done": False, "degraded": False}),
        ("reply", {"delta": "reply ", "done": False, "degraded": False}),
        ("reply", {"delta": "to: ", "done": False, "degraded": False}),
        ("reply", {"delta": "hello", "done": False, "degraded": False}),
        ("reply", {"text": "mock reply to: hello", "done": True, "degraded": False}),
        ("state", {"state": "idle"}),
    ]


def test_minimize_phrase_sends_reply_then_command(ws: WebSocketTestSession) -> None:
    ws.send_json({"v": 0, "type": "say", "id": "1", "payload": {"text": "Minimize, please"}})
    frames = [(f["type"], f["payload"]) for f in _frames_until_idle(ws)]

    assert frames == [
        ("state", {"state": "listening"}),
        ("state", {"state": "routing"}),
        ("transcript", {"text": "Minimize, please"}),
        ("state", {"state": "speaking"}),
        ("reply", {"text": "Minimizing.", "done": True, "degraded": False}),
        ("command", {"name": "window.minimize"}),
        ("state", {"state": "idle"}),
    ]


def test_deep_say_is_offloaded(ws: WebSocketTestSession) -> None:
    ws.send_json({"v": 0, "type": "say", "payload": {"text": "plan my week", "deep": True}})
    frames = _frames_until_idle(ws)

    states = [f["payload"]["state"] for f in frames if f["type"] == "state"]
    assert states[:4] == ["listening", "routing", "offloaded", "idle"]
    replies = [f["payload"] for f in frames if f["type"] == "reply"]
    heavy = "mock heavy reply to: plan my week"
    assert replies == [{"text": heavy, "done": True, "degraded": False}]


@pytest.mark.parametrize("payload", [{}, {"text": ""}, {"text": "   "}, {"text": 1}])
def test_bad_say_gets_error_and_keeps_connection(
    ws: WebSocketTestSession, payload: dict[str, Any]
) -> None:
    ws.send_json({"v": 0, "type": "say", "id": "7", "payload": payload})
    reply = ws.receive_json()
    assert (reply["type"], reply["id"], reply["payload"]["code"]) == ("error", "7", "bad_payload")

    ws.send_json({"v": 0, "type": "ping", "id": "after"})
    assert ws.receive_json()["type"] == "pong"


def test_say_ignores_unknown_payload_fields(ws: WebSocketTestSession) -> None:
    # Additive protocol: a newer app may send fields this agent doesn't know yet.
    ws.send_json({"v": 0, "type": "say", "id": "8", "payload": {"text": "hi", "future": 1}})
    frames = _frames_until_idle(ws)
    assert ("transcript", {"text": "hi"}) in [(f["type"], f["payload"]) for f in frames]


def test_say_without_runtime_is_unavailable() -> None:
    with TestClient(app).websocket_connect("/ws") as ws:  # no lifespan: no voice loop
        ws.receive_json()  # hello
        ws.send_json({"v": 0, "type": "say", "id": "1", "payload": {"text": "hi"}})
        payload = ws.receive_json()["payload"]
        assert payload["code"] == "unavailable"
        assert re.fullmatch(r"[0-9a-f]{32}", payload["trace_id"])  # the request's trace


def test_reply_not_spoken_is_flagged_additively() -> None:
    spoken = _event(ReplyText(text="hi", done=True)).payload
    unspoken = _event(ReplyText(text="hi", done=True, spoken=False)).payload
    assert spoken == {"text": "hi", "done": True, "degraded": False}  # unchanged
    assert unspoken == {"text": "hi", "done": True, "degraded": False, "spoken": False}


class FakeMic:
    """``MicSource.start_listening`` without a mic: it reports ``Wake``, then stays
    listening (a press while listening is ignored)."""

    def __init__(self, loop: VoiceLoop) -> None:
        self.loop = loop
        self.presses = 0

    def start_listening(self, trace_id: str | None = None) -> bool:
        self.presses += 1
        if self.presses > 1:
            return False
        self.loop.submit(Wake(trace_id))
        return True


@pytest.fixture
def mic(client: TestClient) -> FakeMic:
    runtime: Runtime = client.app.state.runtime  # type: ignore[attr-defined]
    runtime.mic = FakeMic(runtime.loop)  # type: ignore[assignment]
    return runtime.mic  # type: ignore[return-value]


def test_listen_starts_listening(mic: FakeMic, ws: WebSocketTestSession) -> None:
    # Tap to talk (ADR 0014): Runtime.start_listening(), like the wake word; the turn starts
    # in Listening and the mic's utterance (ended by VAD) continues it. Unknown payload
    # fields are ignored.
    ws.send_json({"v": 0, "type": "listen", "id": "l-1", "payload": {"future": 1}})
    frame = ws.receive_json()
    assert (frame["type"], frame["payload"]["state"]) == ("state", "listening")
    assert re.fullmatch(r"[0-9a-f]{32}", frame["payload"]["trace_id"])  # the turn's trace

    # A press while listening is ignored: no error, no new turn.
    ws.send_json({"v": 0, "type": "listen", "id": "l-2"})
    ws.send_json({"v": 0, "type": "ping", "id": "after"})
    assert ws.receive_json()["type"] == "pong"
    assert mic.presses == 2


def test_listen_without_a_mic_is_unavailable(ws: WebSocketTestSession) -> None:
    assert app.state.runtime.mic is None  # no mic hardware in the tests
    ws.send_json({"v": 0, "type": "listen", "id": "l-3"})
    reply = ws.receive_json()
    assert (reply["type"], reply["id"], reply["payload"]["code"]) == (
        "error",
        "l-3",
        "unavailable",
    )


def test_listen_when_the_loop_is_busy() -> None:
    runtime = SimpleNamespace(loop=SimpleNamespace(busy=True), start_listening=lambda: True)
    request = protocol.Envelope(v=0, type="listen", id="l-4")
    reply = _listen(request, runtime)  # type: ignore[arg-type]
    assert reply is not None and (reply.id, reply.payload["code"]) == ("l-4", "busy")


def test_listen_without_runtime_is_unavailable() -> None:
    with TestClient(app).websocket_connect("/ws") as ws:  # no lifespan: no voice loop
        ws.receive_json()  # hello
        ws.send_json({"v": 0, "type": "listen", "id": "l-2"})
        reply = ws.receive_json()
        assert (reply["type"], reply["id"], reply["payload"]["code"]) == (
            "error",
            "l-2",
            "unavailable",
        )
