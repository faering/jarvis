"""Turn tracing: the span API, its records and the spans of a voice turn."""

import asyncio
import logging
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from test_loop import JOINED, WEATHER, ScriptLLM, ScriptSTT, cut_off, running
from test_tools import ToolScriptLLM, call

from jarvis_agent import tracing
from jarvis_agent.config import load_config
from jarvis_agent.logs import LineFormatter, traced
from jarvis_agent.logs.format import ATTRIBUTES
from jarvis_agent.loop import Utterance, Wake
from jarvis_agent.main import app
from jarvis_agent.tools import BUILTIN, builtin_tools

# show_presence is offered only once an app announced its screens
OFFERED = sum(1 for tool in BUILTIN if tool.name != "show_presence")


class Spans(logging.Handler):
    """Collects the ``span`` records: name, trace id and attributes."""

    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)

    def named(self, name: str) -> list[dict[str, Any]]:
        return [self.attrs(r) for r in self.records if r.getMessage() == name]

    def one(self, name: str) -> dict[str, Any]:
        [found] = self.named(name)
        return found

    @staticmethod
    def attrs(record: logging.LogRecord) -> dict[str, Any]:
        return {"trace_id": record.trace_id, **getattr(record, ATTRIBUTES)}


@pytest.fixture
def spans() -> Iterator[Spans]:
    logger = logging.getLogger("jarvis_agent.span")
    handler, level = Spans(), logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)  # tests don't configure logging: the root stays at WARN
    tracing.configure(enabled=True)
    try:
        yield handler
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)
        tracing.configure(enabled=True)


# ---- the API -----------------------------------------------------------------------------


def test_spans_nest_under_the_turns_trace(spans: Spans) -> None:
    with traced() as trace_id, tracing.span("turn", source="say") as root:
        with tracing.span("llm", model="m") as llm:
            llm.mark("first_token")
            llm.set(chars=12)
    turn, child = spans.one("turn"), spans.one("llm")
    assert turn["trace_id"] == child["trace_id"] == trace_id
    assert root.context is not None and child["parent_id"] == root.context.span_id
    assert "parent_id" not in turn and turn["source"] == "say"
    assert re.fullmatch(r"[0-9a-f]{16}", child["span_id"])
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z", child["start"])
    assert child["status"] == "ok" and child["model"] == "m" and child["chars"] == 12
    assert 0 <= child["first_token_ms"] <= child["duration_ms"] <= turn["duration_ms"]
    assert [r.getMessage() for r in spans.records] == ["llm", "turn"]  # written on end


def test_a_span_line_uses_the_log_format(spans: Spans) -> None:
    with traced() as trace_id, tracing.span("stt", model="whisper"):
        pass
    line = LineFormatter().format(spans.records[0])
    assert f"[INFO ] [agent] [span] [{trace_id[:8]}] stt  span_id=" in line
    assert " status=ok model=whisper" in line


def test_errors_and_cancellations_are_recorded_and_reraised(spans: Spans) -> None:
    async def cancelled() -> None:
        with tracing.span("llm"):
            await asyncio.sleep(10)

    async def main() -> None:
        with traced():
            with pytest.raises(ValueError), tracing.span("stt"):
                raise ValueError("bad audio")
            task = asyncio.create_task(cancelled())
            await asyncio.sleep(0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task

    asyncio.run(main())
    assert spans.one("stt")["status"] == "error"
    assert spans.one("stt")["error.type"] == "ValueError"
    assert spans.one("llm")["status"] == "cancelled" and "error.type" not in spans.one("llm")


def test_no_spans_outside_a_turn_or_when_off(spans: Spans) -> None:
    with tracing.span("stt") as outside:
        outside.set(chars=1)
    tracing.configure(enabled=False)
    with traced(), tracing.span("stt") as off:
        off.mark("first_token")
    assert not outside.recording and not off.recording
    assert spans.records == []


def test_an_explicit_parent_carries_the_trace_to_another_task(spans: Spans) -> None:
    async def elsewhere(parent: tracing.SpanContext | None) -> None:
        with tracing.span("tts", parent=parent):
            pass

    async def main() -> str:
        with traced() as trace_id, tracing.span("turn"):
            parent = tracing.current()
        await asyncio.create_task(elsewhere(parent))  # created outside the turn
        return trace_id

    trace_id = asyncio.run(main())
    turn, tts = spans.one("turn"), spans.one("tts")
    assert tts["trace_id"] == trace_id and tts["parent_id"] == turn["span_id"]


def test_a_parent_left_over_from_another_turn_is_ignored(spans: Spans) -> None:
    with traced(), tracing.span("turn"):
        stale = tracing.activate(None)
        tracing.reset(stale)
        with traced() as other:  # a new trace while the old span is still current
            with tracing.span("stt"):
                pass
    stt = spans.one("stt")
    assert stt["trace_id"] == other and "parent_id" not in stt


def test_end_writes_once(spans: Spans) -> None:
    with traced():
        started = tracing.start_span("turn", parent=None)
        started.end()
        started.end()
    assert len(spans.named("turn")) == 1


# ---- config ------------------------------------------------------------------------------


def test_tracing_is_on_by_default_and_env_switches_it_off(tmp_path: Path) -> None:
    assert load_config({}).logging.tracing is True
    assert load_config({"JARVIS_TRACING": "off"}).logging.tracing is False
    file = tmp_path / "jarvis.toml"
    file.write_text("[logging]\ntracing = false\n")
    assert load_config({"JARVIS_CONFIG": str(file)}).logging.tracing is False


# ---- the voice loop and the WebSocket ----------------------------------------------------


@pytest.mark.anyio
async def test_a_voice_turn_is_one_trace_with_a_span_per_stage(spans: Spans) -> None:
    async with running(ScriptLLM(["Hello ", "there."])) as h:
        h.loop.submit(Utterance(audio=b"RIFF..."))
        await h.events.until_idle_after(1)
    turn = spans.one("turn")
    assert turn["source"] == "voice" and turn["outcome"] == "done"
    for name in ("stt", "route", "llm", "tts", "playback"):
        stage = spans.named(name)[0]
        assert stage["trace_id"] == turn["trace_id"], name
        assert stage["parent_id"] == turn["span_id"], name
    llm = spans.one("llm")
    assert llm["provider"] == "local" and llm["layer"] == "cpu" and llm["model"] == "ScriptLLM"
    assert llm["chars"] == len("Hello there.") and "first_token_ms" in llm
    assert spans.one("route")["route"] == "hot"
    assert spans.named("playback")[0]["bytes"] > 0


@pytest.mark.anyio
async def test_a_tool_turn_has_an_llm_span_per_round_and_a_tool_span_per_call(
    spans: Spans,
) -> None:
    llm = ToolScriptLLM([call("current_time", id="a"), call("nope", id="b")], ["Two."])
    async with running(llm, tools=builtin_tools()) as h:
        h.loop.say("what time is it")
        await h.events.until_idle_after(1)
    turn = spans.one("turn")
    rounds = spans.named("llm")
    assert [(r["tools"], r.get("tool_calls")) for r in rounds] == [
        (OFFERED, 2),
        (OFFERED, None),
    ]
    ok, unknown = spans.named("tool")
    assert ok["tool"] == "current_time" and ok["outcome"] == "ok" and ok["status"] == "ok"
    assert unknown["outcome"] == "unknown" and unknown["status"] == "error"
    assert unknown["error.type"] == "unknown"
    for span in (*rounds, ok, unknown):
        assert span["trace_id"] == turn["trace_id"] and span["parent_id"] == turn["span_id"]


@pytest.mark.anyio
async def test_a_barged_in_turn_ends_its_spans_as_cancelled(spans: Spans) -> None:
    llm = ScriptLLM(["Hel", "lo."], ["Second."], gates={"lo."})
    async with running(llm) as h:
        h.loop.say("first")
        await h.events.until(lambda: any(getattr(e, "delta", None) for e in h.events.events))
        h.loop.say("second")
        await h.events.until_idle_after(1)
    first, second = spans.named("turn")[:2]
    assert first["outcome"] == "barged_in"
    cancelled = [s for s in spans.named("llm") if s["trace_id"] == first["trace_id"]]
    assert cancelled[0]["status"] == "cancelled"
    assert second["trace_id"] != first["trace_id"]


@pytest.mark.anyio
async def test_a_continued_turn_has_a_join_span_over_its_stt(spans: Spans) -> None:
    stt = ScriptSTT(WEATHER, gates={b"p1"})
    async with cut_off(stt, speaking=False) as (h, _, clock):
        clock.now += 1
        h.loop.submit(Wake())
        h.loop.submit(Utterance(audio=b"p2"))
        await h.events.until(lambda: len(h.events.replies) == 1)
        h.sink.hold = False
        await h.sink.stop()  # let the reply play out, so the turn ends
        await h.events.until_idle_after(1)
    cut, continued = spans.named("turn")[:2]
    assert (cut["outcome"], continued["source"]) == ("continued", "continuation")
    assert continued["continues"] == cut["trace_id"]
    join = spans.one("join")
    assert join["parent_id"] == continued["span_id"] and join["retranscribed"] is True
    assert join["chars"] == len(JOINED)
    stts = [s for s in spans.named("stt") if s["trace_id"] == continued["trace_id"]]
    assert len(stts) == 2 and all(s["parent_id"] == join["span_id"] for s in stts)


def test_each_websocket_request_is_a_traced_span(spans: Spans) -> None:
    with TestClient(app).websocket_connect("/ws") as ws:
        ws.receive_json()  # hello
        ws.send_json({"v": 0, "type": "ping", "id": "1"})
        assert ws.receive_json()["type"] == "pong"
    request = spans.one("ws.request")
    assert request["reply"] == "pong" and len(request["trace_id"]) == 32
