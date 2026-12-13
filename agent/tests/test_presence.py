"""Switching the presence screen by voice (#144): the screens the app announces, the fixed
phrases, the ``show_presence`` tool and the ``presence.show`` command over the WebSocket."""

from typing import Any

import pytest
from starlette.testclient import WebSocketTestSession
from test_loop import running
from test_runtime import _frames_until_idle, agent_env, client, ws  # noqa: F401 (fixtures)
from test_tools import ToolScriptLLM, call

from jarvis_agent.loop import Command, ReplyText
from jarvis_agent.loop.voice import DONE
from jarvis_agent.screens import AppScreens, Screens, ScreensPayload
from jarvis_agent.tools import BUILTIN, ToolContext, builtin_tools
from jarvis_agent.tools.builtin import ScreenParams, show_presence

pytestmark = pytest.mark.anyio

CATALOGUE = Screens(("face", "orb", "ambient"), "face")


def frame(type_: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {"v": 0, "type": type_, "id": None, "payload": payload}


# ---- what the app announced -------------------------------------------------------------


def test_the_payload_keeps_only_well_formed_ids() -> None:
    payload = ScreensPayload.model_validate(
        {"available": ["face", "Orb!", "orb", "face", "x" * 40], "active": "Orb!", "extra": 1}
    )
    assert payload.screens() == Screens(("face", "orb"), None)


def test_the_latest_connected_app_wins() -> None:
    screens = AppScreens()
    assert screens.current is None
    screens.announce("a", CATALOGUE)
    screens.announce("b", Screens(("orb",), "orb"))
    assert screens.current == Screens(("orb",), "orb")
    screens.announce("a", Screens(CATALOGUE.available, "orb"))  # a switched: newest again
    assert screens.current == Screens(CATALOGUE.available, "orb")
    screens.forget("a")
    assert screens.current == Screens(("orb",), "orb")
    screens.forget("b")
    assert screens.current is None
    screens.announce("c", Screens(()))
    assert screens.current is None  # an empty catalogue offers nothing


# ---- the tool -----------------------------------------------------------------------------


async def test_show_presence_sends_the_command_with_the_screen() -> None:
    sent: list[tuple[Any, dict[str, str]]] = []
    context = ToolContext(lambda c, **args: sent.append((c, args)), screens=CATALOGUE)
    text = await show_presence(ScreenParams(screen="orb"), context)
    assert text == "The app was asked to show the orb screen."
    assert sent == [("presence.show", {"screen": "orb"})]

    text = await show_presence(ScreenParams(screen="hologram"), context)
    assert text == "error: no screen 'hologram' (screens: face, orb, ambient)"
    assert len(sent) == 1


async def test_the_loop_offers_show_presence_once_the_app_announced_screens() -> None:
    llm = ToolScriptLLM(["plain answer"])
    async with running(llm, tools=builtin_tools()) as h:
        h.loop.say("hello")
        await h.events.until_idle_after(1)
        h.loop.screens.announce("app", CATALOGUE)
        h.loop.say("hello again")
        await h.events.until_idle_after(2)
    assert llm.offered() == [
        [t.name for t in BUILTIN if t.name != "show_presence"],
        [t.name for t in BUILTIN],
    ]
    spec = next(t for t in llm.calls[1][1] or [] if t["function"]["name"] == "show_presence")
    screen = spec["function"]["parameters"]["properties"]["screen"]
    assert screen["enum"] == ["face", "orb", "ambient"]


async def test_a_show_presence_call_sends_presence_show() -> None:
    llm = ToolScriptLLM([call("show_presence", '{"screen": "orb"}')], [])
    async with running(llm, tools=builtin_tools()) as h:
        h.loop.screens.announce("app", CATALOGUE)
        h.loop.say("I'd like the orb on screen")
        await h.events.until_idle_after(1)
        commands = [e for e in h.events.events if isinstance(e, Command)]
        assert commands == [Command("presence.show", "orb")]
        assert h.events.replies == [ReplyText(text=DONE, done=True)]


async def test_the_phrase_switches_without_the_model() -> None:
    llm = ToolScriptLLM(["never asked"])
    async with running(llm) as h:
        h.loop.screens.announce("app", CATALOGUE)
        h.loop.say("Jarvis, show the orb.")
        await h.events.until_idle_after(1)
        commands = [e for e in h.events.events if isinstance(e, Command)]
        assert commands == [Command("presence.show", "orb")]
        assert h.events.replies == [ReplyText(text="Showing the orb.", done=True)]
        assert llm.calls == []


# ---- over the WebSocket -------------------------------------------------------------------


def test_screens_then_the_phrase_sends_presence_show(ws: WebSocketTestSession) -> None:  # noqa: F811
    ws.send_json(frame("screens", {"available": ["face", "orb", "ambient"], "active": "face"}))
    ws.send_json(frame("say", {"text": "show the orb"}))
    frames = [(f["type"], f["payload"]) for f in _frames_until_idle(ws)]
    assert ("reply", {"text": "Showing the orb.", "done": True, "degraded": False}) in frames
    assert ("command", {"name": "presence.show", "screen": "orb"}) in frames


def test_without_screens_the_phrase_goes_to_the_model(ws: WebSocketTestSession) -> None:  # noqa: F811
    ws.send_json(frame("say", {"text": "show the orb"}))
    frames = [(f["type"], f["payload"]) for f in _frames_until_idle(ws)]
    assert not any(kind == "command" for kind, _ in frames)


def test_a_bad_screens_payload_is_an_error(ws: WebSocketTestSession) -> None:  # noqa: F811
    ws.send_json({"v": 0, "type": "screens", "id": "s1", "payload": {"available": "face"}})
    reply = ws.receive_json()
    assert (reply["type"], reply["id"], reply["payload"]["code"]) == ("error", "s1", "bad_payload")
