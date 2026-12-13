"""ASGI entrypoint: health, version and the WebSocket the Tauri app connects to."""

import asyncio
import json
import logging

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from jarvis_agent import protocol, tracing
from jarvis_agent.logs import current_trace_id, kv, traced
from jarvis_agent.logs.watch import Alert
from jarvis_agent.loop import (
    Command,
    LoopBusy,
    LoopEvent,
    ReplyText,
    StateChanged,
    Transcript,
    VoiceLoop,
)
from jarvis_agent.runtime import Runtime, lifespan
from jarvis_agent.screens import ScreensPayload
from jarvis_agent.version import BuildInfo, build_info

log = logging.getLogger(__name__)

# Frames waiting to be sent to one client. A client this far behind is too slow: new
# frames are dropped (and logged) rather than stalling the voice loop.
OUTBOX_SIZE = 256

app = FastAPI(title="Jarvis agent", version=build_info()["version"], lifespan=lifespan)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/version")
async def version() -> BuildInfo:
    """Build provenance; ``version`` is the agent's canonical version (the app has its own)."""
    return build_info()


@app.websocket("/ws")
async def ws(websocket: WebSocket) -> None:
    await websocket.accept()
    await _send(websocket, protocol.hello(build_info()["version"]))
    # One writer per connection, so replies and voice loop events never interleave sends.
    outbox: asyncio.Queue[protocol.Envelope] = asyncio.Queue(maxsize=OUTBOX_SIZE)
    runtime: Runtime | None = getattr(websocket.app.state, "runtime", None)
    loop = runtime.loop if runtime is not None else None
    unsubscribe = loop.subscribe(lambda event: _post(outbox, _event(event))) if loop else None
    if loop is not None:
        # A new client learns the current state right away, not at the next change.
        _post(outbox, protocol.state(loop.state.value))
    watcher = runtime.logs if runtime is not None else None
    unwatch = watcher.subscribe(lambda a: _post(outbox, _alert(a))) if watcher else None
    for active in watcher.active if watcher is not None else []:
        _post(outbox, _alert(active))  # raised before this client connected
    writer = asyncio.create_task(_write(websocket, outbox), name="ws-writer")
    try:
        while True:
            # receive() rather than receive_text(): a binary frame must yield an error
            # reply, not a KeyError that kills the connection.
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return
            text = message.get("text")
            # Each request is a trace: a ``ws.request`` span, then the turn it starts.
            with traced(), tracing.span("ws.request") as span:
                if text is None:
                    reply = protocol.error("bad_frame", "binary frames are not supported")
                else:
                    reply = _handle(text, runtime, websocket)
                if reply is not None:
                    span.set(reply=reply.type)
            if reply is not None:
                _post(outbox, reply)
    finally:
        if loop is not None:
            loop.screens.forget(websocket)
        if unsubscribe is not None:
            unsubscribe()
        if unwatch is not None:
            unwatch()
        writer.cancel()
        await asyncio.gather(writer, return_exceptions=True)


def _handle(raw: str, runtime: Runtime | None, client: object = None) -> protocol.Envelope | None:
    """Map one inbound frame to its reply (None: the answer comes as loop events). Bad input
    yields an error, never a disconnect."""
    try:
        request = protocol.Envelope.model_validate(json.loads(raw))
    except json.JSONDecodeError:
        return protocol.error("bad_json", "frame is not valid JSON")
    except ValidationError as exc:
        return protocol.error("bad_envelope", str(exc.errors(include_url=False)))

    match request.type:
        case "ping":
            return protocol.pong(request)
        case "say":
            return _say(request, runtime.loop if runtime is not None else None)
        case "listen":
            return _listen(request, runtime)
        case "screens":
            return _screens(request, runtime, client)
        case _:
            return protocol.error("unknown_type", f"unknown type {request.type!r}", request.id)


def _say(request: protocol.Envelope, loop: VoiceLoop | None) -> protocol.Envelope | None:
    try:
        say = protocol.SayPayload.model_validate(request.payload)
    except ValidationError as exc:
        return protocol.error("bad_payload", str(exc.errors(include_url=False)), request.id)
    # The request's trace (``ws``): the voice loop logs "turn started" with it; a refusal
    # logs it here.
    trace_id = current_trace_id()
    if loop is None:
        log.warning("say refused: no voice loop", extra=kv(trace_id=trace_id))
        message = "the voice loop is not running"
        return protocol.error("unavailable", message, request.id, trace_id=trace_id)
    try:
        loop.say(say.text, deep=say.deep, trace_id=trace_id)
    except LoopBusy:
        log.warning("say refused: loop busy", extra=kv(trace_id=trace_id))
        message = "too many requests are waiting; try again"
        return protocol.error("busy", message, request.id, trace_id=trace_id)
    return None


def _listen(request: protocol.Envelope, runtime: Runtime | None) -> protocol.Envelope | None:
    """Tap to talk (ADR 0014): ``Runtime.start_listening()``, like the wake word. The payload
    is empty; unknown fields are ignored (additive). Voice activity detection ends the turn;
    a press soon after a cut-off continues it (#294). A press while listening is ignored."""
    if runtime is None:
        log.warning("listen refused: no voice loop")
        return protocol.error("unavailable", "the voice loop is not running", request.id)
    if runtime.loop.busy:
        log.warning("listen refused: loop busy")
        return protocol.error("busy", "too many requests are waiting; try again", request.id)
    if not runtime.start_listening():
        if runtime.mic is None:
            log.warning("listen refused: no mic")
            return protocol.error("unavailable", "no microphone", request.id)
        log.debug("listen ignored: already listening")
    return None


def _screens(
    request: protocol.Envelope, runtime: Runtime | None, client: object
) -> protocol.Envelope | None:
    """The app's presence screens (#144): kept per connection, so the fixed phrases and the
    ``show_presence`` tool offer only those. Without a voice loop there is nothing to do."""
    try:
        payload = ScreensPayload.model_validate(request.payload)
    except ValidationError as exc:
        return protocol.error("bad_payload", str(exc.errors(include_url=False)), request.id)
    if runtime is not None:
        screens = payload.screens()
        runtime.loop.screens.announce(client, screens)
        log.debug(
            "app screens",
            extra=kv(available=",".join(screens.available), active=screens.active or ""),
        )
    return None


def _event(event: LoopEvent) -> protocol.Envelope:
    """A loop event as a frame, with its turn's ``trace_id``."""
    match event:
        case StateChanged(state):
            return protocol.state(state.value, trace_id=event.trace_id)
        case Transcript(text):
            return protocol.transcript(text, trace_id=event.trace_id)
        case ReplyText(delta, text, done, degraded, spoken):
            return protocol.reply(
                delta=delta,
                text=text,
                done=done,
                degraded=degraded,
                spoken=spoken,
                trace_id=event.trace_id,
            )
        case Command(name, screen):
            return protocol.command(name, screen=screen, trace_id=event.trace_id)


def _alert(alert: Alert) -> protocol.Envelope:
    return protocol.alert(alert.code, alert.message, active=alert.active)


def _post(outbox: asyncio.Queue[protocol.Envelope], envelope: protocol.Envelope) -> None:
    try:
        outbox.put_nowait(envelope)
    except asyncio.QueueFull:
        log.warning("client too slow, dropped a frame", extra=kv(type=envelope.type))


async def _write(websocket: WebSocket, outbox: asyncio.Queue[protocol.Envelope]) -> None:
    try:
        while True:
            await _send(websocket, await outbox.get())
    except WebSocketDisconnect:
        return


async def _send(websocket: WebSocket, envelope: protocol.Envelope) -> None:
    await websocket.send_text(envelope.model_dump_json())
