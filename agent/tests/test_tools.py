"""Tool calling (#128): the registry, the built-in tools, the switch, and the voice loop
running a fake tool-calling model."""

import asyncio
from collections.abc import AsyncIterator, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from pydantic import BaseModel
from test_loop import ScriptLLM, running

from jarvis_agent.backends import BackendError, ChatMessage, ToolCall
from jarvis_agent.commands import AppCommand
from jarvis_agent.config import ConfigError, load_config, schema
from jarvis_agent.loop import Command, ReplyText
from jarvis_agent.loop.voice import DONE
from jarvis_agent.models import ModelEntry, load_catalogue
from jarvis_agent.runtime import _tools
from jarvis_agent.tools import (
    BUILTIN,
    TOOL_HINT,
    Tool,
    ToolContext,
    ToolRegistry,
    builtin_tools,
)
from jarvis_agent.tools.builtin import NoParams, current_time

pytestmark = pytest.mark.anyio

type Step = str | ToolCall


class ToolScriptLLM:
    """A fake tool-calling model: each call plays the next scripted round (text chunks and
    ``ToolCall``s; the last round repeats). Records each call's messages and offered tools
    (None = a plain ``stream``). ``refuse_tools``: a 400 whenever tools are offered."""

    def __init__(self, *rounds: Sequence[Step], refuse_tools: bool = False) -> None:
        self.rounds = [list(r) for r in rounds] or [["answer"]]
        self.calls: list[tuple[list[ChatMessage], list[dict[str, Any]] | None]] = []
        self.refuse_tools = refuse_tools

    def _next(self, messages: list[ChatMessage], tools: list[dict[str, Any]] | None) -> list[Step]:
        self.calls.append((messages, tools))
        return self.rounds[min(len(self.calls), len(self.rounds)) - 1]

    async def chat(self, messages: list[ChatMessage]) -> str:
        return "".join(s for s in self._next(messages, None) if isinstance(s, str))

    async def stream(self, messages: list[ChatMessage]) -> AsyncIterator[str]:
        for step in self._next(messages, None):
            if isinstance(step, str):
                yield step

    async def stream_turn(
        self, messages: list[ChatMessage], tools: list[dict[str, Any]]
    ) -> AsyncIterator[str | ToolCall]:
        if self.refuse_tools and tools:
            self.calls.append((messages, tools))
            raise BackendError("llm", "HTTP 400: does not support tools", status_code=400)
        for step in self._next(messages, tools):
            yield step

    def offered(self) -> list[list[str] | None]:
        return [
            None if tools is None else [t["function"]["name"] for t in tools]
            for _, tools in self.calls
        ]

    def tool_messages(self, call: int) -> list[str]:
        return [m["content"] for m in self.calls[call][0] if m["role"] == "tool"]


def call(name: str, arguments: str = "{}", id: str = "c1") -> ToolCall:
    return ToolCall(id, name, arguments)


# offered while no app announced its screens
BOTH = [tool.name for tool in BUILTIN if tool.name != "show_presence"]


# ---- the registry ----------------------------------------------------------------------


class Note(BaseModel):
    title: str
    body: str = ""


async def _echo(params: Note, context: ToolContext) -> str:
    return f"noted {params.title}"


def test_specs_are_the_openai_tools_format_without_pydantic_titles() -> None:
    registry = ToolRegistry.of([Tool("note", "Take a note.", Note, _echo)])
    assert registry.specs() == [
        {
            "type": "function",
            "function": {
                "name": "note",
                "description": "Take a note.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},  # a parameter named title stays
                        "body": {"type": "string", "default": ""},
                    },
                    "required": ["title"],
                },
            },
        }
    ]
    assert builtin_tools().names == sorted([*BOTH, "show_presence"])
    assert builtin_tools().specs()[0]["function"]["parameters"] == {
        "type": "object",
        "properties": {},
        "additionalProperties": False,
    }


def test_tool_names_are_checked_and_unique() -> None:
    with pytest.raises(ValueError, match="must match"):
        Tool("window.minimize", "dots are not allowed by the OpenAI API", NoParams, current_time)
    registry = builtin_tools()
    with pytest.raises(ValueError, match="already registered"):
        registry.register(registry.tools["current_time"])


async def test_every_failure_is_a_result_for_the_model() -> None:
    async def boom(_: NoParams, __: ToolContext) -> str:
        raise RuntimeError("secret detail")

    async def slow(_: NoParams, __: ToolContext) -> str:
        await asyncio.Event().wait()
        return "never"

    async def long(_: NoParams, __: ToolContext) -> str:
        return "x" * 50

    registry = ToolRegistry.of(
        [
            Tool("note", "", Note, _echo),
            Tool("boom", "", NoParams, boom),
            Tool("slow", "", NoParams, slow, timeout_s=0.01),
            Tool("long", "", NoParams, long),
            Tool("wipe", "", NoParams, long, sensitive=True),
        ],
        max_result_chars=10,
    )
    context = ToolContext()

    async def run(name: str, arguments: str = "{}") -> tuple[str, str]:
        result = await registry.run(call(name, arguments), context)
        return result.outcome, result.content

    assert await run("note", '{"title": "milk"}') == ("ok", "noted milk")
    assert await run("nope") == (
        "unknown",
        "error: no tool 'nope' (tools: boom, long, note, slow, wipe)",
    )
    outcome, text = await run("note", '{"body": 1}')
    assert outcome == "invalid_arguments" and "title: Field required" in text
    assert (await run("note", "not json"))[0] == "invalid_arguments"
    assert await run("boom") == ("error", "error: the tool failed (RuntimeError)")
    assert await run("slow") == ("timeout", "error: no answer within 0.01s")
    assert await run("long") == ("ok", "x" * 9 + "…")
    assert (await run("wipe"))[0] == "refused"  # needs a confirmation flow first


async def test_current_time_says_date_weekday_and_zone() -> None:
    now = datetime(2026, 12, 13, 14, 5, tzinfo=timezone(timedelta(hours=1), "CET"))
    text = await current_time(NoParams(), ToolContext(now=lambda: now))
    assert text == "Sunday 13 December 2026, 14:05 (CET, UTC+01:00)"


async def test_minimize_window_sends_the_app_command() -> None:
    sent: list[AppCommand] = []
    result = await builtin_tools().run(call("minimize_window"), ToolContext(sent.append))
    assert result.ok and sent == [AppCommand.WINDOW_MINIMIZE]


# ---- the switch ------------------------------------------------------------------------

TOOLED = ModelEntry(roles=("llm",), runtime="ollama", source="qwen2.5:1.5b", tools=True)
OLLAMA = {"JARVIS_MODEL_LLM": "qwen2.5-1.5b", "JARVIS_RUNTIME_OLLAMA_URL": "http://o:11434/v1"}


def test_tool_calling_follows_the_catalogue_unless_overridden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert not load_config({}).tool_calling()  # no llm assigned
    assert not load_config(OLLAMA).tool_calling()  # qwen2.5-1.5b: tools = false for now
    assert load_config({**OLLAMA, "JARVIS_TOOLS": "ON"}).tool_calling()
    assert not load_config({"JARVIS_TOOLS": "off"}).tool_calling()
    with pytest.raises(ConfigError, match="tools.enabled"):
        load_config({"JARVIS_TOOLS": "maybe"})

    tooled = load_catalogue().model_copy(
        update={"model": {**load_catalogue().model, "qwen2.5-1.5b": TOOLED}}
    )
    monkeypatch.setattr(schema, "load_catalogue", lambda: tooled)
    assert load_config(OLLAMA).tool_calling()  # auto: the catalogue says yes
    assert not load_config({**OLLAMA, "JARVIS_TOOLS": "off"}).tool_calling()


def test_only_language_models_take_the_tools_flag() -> None:
    with pytest.raises(ValueError, match="tools is only for"):
        ModelEntry(roles=("stt",), runtime="speaches", source="x", tools=True)


def test_the_runtime_builds_the_registry_only_when_on() -> None:
    assert _tools(None) is None
    assert _tools(load_config(OLLAMA)) is None
    registry = _tools(load_config({**OLLAMA, "JARVIS_TOOLS": "on"}))
    assert registry is not None and registry.names == sorted([*BOTH, "show_presence"])
    assert registry.timeout_s == 3.0


# ---- the voice loop --------------------------------------------------------------------


async def test_the_model_calls_a_tool_and_answers_with_its_result() -> None:
    llm = ToolScriptLLM([call("current_time")], ["It's ", "five past two."])
    async with running(llm, tools=builtin_tools()) as h:
        h.loop.say("what time is it")
        await h.events.until_idle_after(1)

        assert h.events.replies == [ReplyText(text="It's five past two.", done=True)]
        assert h.sink.played == [b"It's five past two."]
        assert llm.offered() == [BOTH, BOTH]
        system = llm.calls[0][0][0]
        assert system["role"] == "system" and system["content"].endswith(TOOL_HINT)
        second = llm.calls[1][0]
        assert second[-2] == {
            "role": "assistant",
            "content": "",
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "current_time", "arguments": "{}"},
                }
            ],
        }
        assert second[-1]["role"] == "tool" and second[-1]["tool_call_id"] == "c1"
        assert not second[-1]["content"].startswith("error")
        # Only the conversation is remembered, not the tool exchange.
        assert await h.memory() == [
            ("user", "what time is it"),
            ("assistant", "It's five past two."),
        ]


async def test_a_minimize_tool_call_sends_the_command_and_says_done() -> None:
    llm = ToolScriptLLM([call("minimize_window")], [])
    async with running(llm, tools=builtin_tools()) as h:
        h.loop.say("I need to see the desktop behind you")
        await h.events.until_idle_after(1)

        commands = [e for e in h.events.events if isinstance(e, Command)]
        assert commands == [Command("window.minimize")]
        assert h.events.replies == [ReplyText(text=DONE, done=True)]
        assert len({e.trace_id for e in h.events.events}) == 1


async def test_text_before_a_tool_call_is_spoken_and_joined() -> None:
    llm = ToolScriptLLM(["Let me check.", call("current_time")], ["It's two."])
    async with running(llm, tools=builtin_tools()) as h:
        h.loop.say("what time is it")
        await h.events.until_idle_after(1)

        assert h.events.replies == [ReplyText(text="Let me check. It's two.", done=True)]
        assert llm.calls[1][0][-2]["content"] == "Let me check."


async def test_unknown_tools_and_bad_arguments_go_back_to_the_model() -> None:
    llm = ToolScriptLLM(
        [call("open_door", id="a"), call("current_time", '{"zone": 1}', id="b")],
        ["Sorry, I can't."],
    )
    async with running(llm, tools=builtin_tools()) as h:
        h.loop.say("open the door and tell me the time")
        await h.events.until_idle_after(1)

        results = llm.tool_messages(1)
        assert results[0].startswith("error: no tool 'open_door'")
        assert results[1].startswith("error: invalid arguments: zone:")
        assert h.events.replies == [ReplyText(text="Sorry, I can't.", done=True)]


async def test_rounds_are_bounded_and_the_last_one_offers_no_tools() -> None:
    llm = ToolScriptLLM([call("current_time")], [call("current_time"), "It's two."])
    async with running(llm, tools=builtin_tools(), max_tool_rounds=1) as h:
        h.loop.say("what time is it")
        await h.events.until_idle_after(1)

        assert llm.offered() == [BOTH, []]  # the calls in the last round are ignored
        assert h.events.replies == [ReplyText(text="It's two.", done=True)]


async def test_a_backend_refusing_tools_falls_back_to_a_plain_stream() -> None:
    llm = ToolScriptLLM(["plain answer"], refuse_tools=True)
    async with running(llm, tools=builtin_tools()) as h:
        h.loop.say("what time is it")
        await h.events.until_idle_after(1)
        h.loop.say("and now")
        await h.events.until_idle_after(2)

        assert [r.text for r in h.events.replies] == ["plain answer", "plain answer"]
        assert llm.offered() == [BOTH, None, None]  # not offered again after the 400


async def test_tools_off_or_a_backend_without_them_is_the_plain_stream() -> None:
    llm = ToolScriptLLM(["plain"])
    async with running(llm) as h:
        h.loop.say("what time is it")
        await h.events.until_idle_after(1)
    assert llm.offered() == [None]

    plain = ScriptLLM(["no tools here"])  # has no stream_turn
    async with running(plain, tools=builtin_tools()) as h:
        h.loop.say("what time is it")
        await h.events.until_idle_after(1)
        assert h.events.replies == [ReplyText(text="no tools here", done=True)]


async def test_fixed_phrases_stay_the_fast_path() -> None:
    llm = ToolScriptLLM([call("minimize_window")])
    async with running(llm, tools=builtin_tools()) as h:
        h.loop.say("minimize")
        await h.events.until_idle_after(1)
        assert llm.calls == []  # the model was not asked
        assert [e for e in h.events.events if isinstance(e, Command)] == [
            Command("window.minimize")
        ]


async def test_a_barge_in_cancels_a_running_tool() -> None:
    started, cancelled = asyncio.Event(), asyncio.Event()

    async def stuck(_: NoParams, context: ToolContext) -> str:
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return "never"

    registry = ToolRegistry.of([Tool("current_time", "", NoParams, stuck)])
    llm = ToolScriptLLM([call("current_time")], ["second answer"])
    async with running(llm, tools=registry) as h:
        h.loop.say("what time is it")
        await asyncio.wait_for(started.wait(), 2)
        llm.rounds = [["second answer"]]
        h.loop.say("never mind, hello")
        await asyncio.wait_for(cancelled.wait(), 2)
        await h.events.until_idle_after(1)

        assert [r.text for r in h.events.replies] == ["second answer"]
