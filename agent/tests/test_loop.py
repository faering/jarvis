"""The voice loop: state transitions, hot streaming, offload, degradation, barge-in, memory.

Fakes are gated by events instead of sleeps; timeouts only guard against hangs.
"""

import asyncio
import sqlite3
import time
from collections.abc import AsyncIterator, Callable, Collection, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import pytest

from jarvis_agent.backends import LLM, STT, TTS, BackendError, ChatMessage
from jarvis_agent.backends.mock import MockSTT
from jarvis_agent.brain import Brain
from jarvis_agent.loop import (
    Cancel,
    Command,
    LoopBusy,
    LoopEvent,
    LoopState,
    ReplyText,
    ScriptedSource,
    StateChanged,
    Transcript,
    Utterance,
    VoiceLoop,
    Wake,
)
from jarvis_agent.loop.voice import BUSY, CONTINUE_WINDOW_S, DEFAULT_SYSTEM_PROMPT, SORRY, _fit
from jarvis_agent.routing import ComputeLayer, Provider, Reply, Router, Task
from jarvis_agent.speech import SpeechQueue
from jarvis_agent.store import ConversationMemory, State, StoreSettings, Turn, open_state
from jarvis_agent.store.base import Role
from jarvis_agent.tools import ToolRegistry

pytestmark = pytest.mark.anyio

IDLE, LISTENING, ROUTING, SPEAKING, OFFLOADED = (
    LoopState.IDLE,
    LoopState.LISTENING,
    LoopState.ROUTING,
    LoopState.SPEAKING,
    LoopState.OFFLOADED,
)


class ScriptLLM:
    """Streams ``chunks`` (``chat`` returns them joined) and records every prompt. A chunk
    listed in ``gates`` is held until ``release(chunk)``."""

    def __init__(self, *replies: Sequence[str], gates: set[str] | None = None) -> None:
        self.replies = [list(reply) for reply in replies] or [["local answer"]]
        self.prompts: list[list[ChatMessage]] = []
        self.cancelled = False
        self._gates = {chunk: asyncio.Event() for chunk in gates or ()}

    def release(self, chunk: str) -> None:
        self._gates[chunk].set()

    def _next(self, messages: list[ChatMessage]) -> list[str]:
        self.prompts.append(messages)
        return self.replies[min(len(self.prompts), len(self.replies)) - 1]

    async def chat(self, messages: list[ChatMessage]) -> str:
        return "".join(self._next(messages))

    async def stream(self, messages: list[ChatMessage]) -> AsyncIterator[str]:
        for chunk in self._next(messages):
            if gate := self._gates.get(chunk):
                try:
                    await gate.wait()
                except asyncio.CancelledError:
                    self.cancelled = True
                    raise
            yield chunk


class GatedLLM:
    """A heavy model that answers only once ``gate`` is set."""

    def __init__(self) -> None:
        self.gate = asyncio.Event()
        self.prompts: list[list[ChatMessage]] = []

    async def chat(self, messages: list[ChatMessage]) -> str:
        self.prompts.append(messages)
        await self.gate.wait()
        return "heavy answer"

    async def stream(self, messages: list[ChatMessage]) -> AsyncIterator[str]:
        yield await self.chat(messages)


class FailingLLM:
    async def chat(self, messages: list[ChatMessage]) -> str:
        raise BackendError("llm", "HTTP 503", status_code=503)

    async def stream(self, messages: list[ChatMessage]) -> AsyncIterator[str]:
        raise BackendError("llm", "HTTP 503", status_code=503)
        yield ""  # pragma: no cover - makes this an async generator


class PartialLLM:
    """Streams ``First part. `` and then fails."""

    async def chat(self, messages: list[ChatMessage]) -> str:
        raise BackendError("llm", "HTTP 503", status_code=503)

    async def stream(self, messages: list[ChatMessage]) -> AsyncIterator[str]:
        yield "First part. "
        raise BackendError("llm", "connection reset")


class TextTTS:
    async def synthesize(self, text: str) -> bytes:
        return text.encode()


class FailingTTS:
    async def synthesize(self, text: str) -> bytes:
        raise BackendError("tts", "HTTP 503", status_code=503)


class BrokenReplyMemory:
    """Conversation memory whose assistant turns fail inside ``SqliteStore.run`` with a raw
    ``sqlite3.OperationalError`` (as a full disk would); user turns are stored."""

    def __init__(self, state: State) -> None:
        self.state = state

    async def append(self, role: Role, content: str) -> Turn:
        if role == "assistant":

            def fail(conn: sqlite3.Connection) -> None:
                raise sqlite3.OperationalError("database or disk is full")

            await self.state.db.run(fail)
        return await self.state.memory.append(role, content)

    async def recent(self, limit: int = 20) -> list[Turn]:
        return await self.state.memory.recent(limit)

    async def forget(self, ids: Collection[int]) -> None:
        await self.state.memory.forget(ids)

    async def clear(self) -> None:
        await self.state.memory.clear()


class Sink:
    """Records playback. With ``hold=True`` each play waits until ``stop()``."""

    def __init__(self, hold: bool = False) -> None:
        self.hold = hold
        self.played: list[bytes] = []
        self.stops = 0
        self._stop = asyncio.Event()
        self._played = asyncio.Event()

    async def until_played(self, wav: bytes, timeout: float = 2.0) -> None:
        async with asyncio.timeout(timeout):
            while self.played[-1:] != [wav]:
                self._played.clear()
                await self._played.wait()

    async def play(self, wav: bytes) -> None:
        self.played.append(wav)
        self._played.set()
        if self.hold:
            await self._stop.wait()

    async def stop(self) -> None:
        self.stops += 1
        self._stop.set()
        self._stop = asyncio.Event()


class Recorder:
    def __init__(self) -> None:
        self.events: list[LoopEvent] = []
        self._changed = asyncio.Event()

    def __call__(self, event: LoopEvent) -> None:
        self.events.append(event)
        self._changed.set()

    @property
    def states(self) -> list[LoopState]:
        return [e.state for e in self.events if isinstance(e, StateChanged)]

    @property
    def replies(self) -> list[ReplyText]:
        return [e for e in self.events if isinstance(e, ReplyText) and e.done]

    async def until(self, predicate: Callable[[], bool], timeout: float = 2.0) -> None:
        async with asyncio.timeout(timeout):
            while not predicate():
                self._changed.clear()
                await self._changed.wait()

    async def until_idle_after(self, replies: int) -> None:
        """Wait for the ``replies``-th finished reply and the return to Idle after it."""
        await self.until(lambda: len(self.replies) >= replies and self.states[-1] is IDLE)


@dataclass
class Harness:
    loop: VoiceLoop
    events: Recorder
    router: Router
    state: State
    sink: Sink
    speech: SpeechQueue
    handles: list[asyncio.Task[Reply]]

    async def memory(self) -> list[tuple[str, str]]:
        return [(turn.role, turn.content) for turn in await self.state.memory.recent()]


@asynccontextmanager
async def running(
    llm: LLM,
    heavy: LLM | None = None,
    *,
    sink: Sink | None = None,
    stt: STT | None = None,
    max_turns: int = 16,
    max_offloads: int = 4,
    max_pending: int = 64,
    tts: TTS | None = None,
    memory: Callable[[State], ConversationMemory] | None = None,
    clock: Callable[[], float] | None = None,
    continue_window_s: float = CONTINUE_WINDOW_S,
    tools: ToolRegistry | None = None,
    max_tool_rounds: int = 2,
    brain: Brain | None = None,
) -> AsyncIterator[Harness]:
    state = await open_state(StoreSettings(db=":memory:"))
    router = Router(
        [
            Provider("local", ComputeLayer.CPU, llm),
            Provider("heavy", ComputeLayer.REMOTE, heavy),
        ]
    )
    handles: list[asyncio.Task[Reply]] = []
    offload = router.offload

    def spy(task: Task) -> asyncio.Task[Reply]:
        handles.append(offload(task))
        return handles[-1]

    router.offload = spy  # type: ignore[method-assign]
    sink = sink or Sink()
    speech = SpeechQueue(tts or TextTTS(), sink, max_turns=max_turns, max_pending=max_pending)
    speech.start()
    conversation = memory(state) if memory else state.memory
    loop = VoiceLoop(
        router,
        speech,
        stt or MockSTT(),
        conversation,
        max_offloads=max_offloads,
        continue_window_s=continue_window_s,
        clock=clock or time.monotonic,
        tools=tools,
        max_tool_rounds=max_tool_rounds,
        brain=brain,
    )
    events = Recorder()
    loop.subscribe(events)
    loop.start()
    try:
        yield Harness(loop, events, router, state, sink, speech, handles)
    finally:
        await loop.aclose()
        await router.aclose()
        await speech.aclose()
        await state.aclose()


async def test_hot_reply_streams_into_speech() -> None:
    llm = ScriptLLM(["Hello there. ", "How are ", "you?"])
    async with running(llm) as h:
        h.loop.say("hi")
        await h.events.until_idle_after(1)

        assert h.events.states == [LISTENING, ROUTING, SPEAKING, IDLE]
        assert h.events.events[2] == Transcript("hi")
        deltas = [e.delta for e in h.events.events if isinstance(e, ReplyText) and not e.done]
        assert deltas == ["Hello there. ", "How are ", "you?"]
        assert h.events.replies == [ReplyText(text="Hello there. How are you?", done=True)]
        assert h.sink.played == [b"Hello there.", b"How are you?"]
        assert h.handles == []  # never offloaded
        assert await h.memory() == [("user", "hi"), ("assistant", "Hello there. How are you?")]


async def test_minimize_phrase_sends_the_command_without_the_model() -> None:
    llm = ScriptLLM(["should not be used"])
    async with running(llm) as h:
        h.loop.say("Jarvis, minimize.")
        await h.events.until_idle_after(1)

        assert h.events.states == [LISTENING, ROUTING, SPEAKING, IDLE]
        assert h.events.replies == [ReplyText(text="Minimizing.", done=True)]
        commands = [e for e in h.events.events if isinstance(e, Command)]
        assert commands == [Command("window.minimize")]
        # The confirmation comes first, then the command, all in one turn.
        kinds = [type(e).__name__ for e in h.events.events]
        assert kinds.index("ReplyText") < kinds.index("Command")
        assert len({e.trace_id for e in h.events.events}) == 1
        assert h.sink.played == [b"Minimizing."]
        assert llm.prompts == []  # the model was not asked
        assert await h.memory() == []  # control, not conversation


async def test_audio_source_goes_through_stt() -> None:
    source = ScriptedSource([Wake(), Utterance(audio=b"RIFF...")])
    async with running(ScriptLLM(["ok"]), stt=MockSTT("what time is it")) as h:
        h.loop.attach(source)
        await h.events.until_idle_after(1)

        assert h.events.states == [LISTENING, ROUTING, SPEAKING, IDLE]
        assert Transcript("what time is it") in h.events.events


async def test_cancel_returns_to_idle() -> None:
    async with running(ScriptLLM()) as h:
        h.loop.submit(Wake())
        h.loop.submit(Cancel())
        await h.events.until(lambda: h.events.states == [LISTENING, IDLE])
        assert h.loop.state is IDLE


async def test_empty_transcript_returns_to_idle_silently() -> None:
    async with running(ScriptLLM(), stt=MockSTT("  ")) as h:
        h.loop.submit(Utterance(audio=b"noise"))
        await h.events.until(lambda: h.events.states == [LISTENING, ROUTING, IDLE])
        assert h.events.replies == []
        assert await h.memory() == []


async def test_heavy_task_is_offloaded_and_spoken_when_ready() -> None:
    heavy = GatedLLM()
    async with running(ScriptLLM(["quick answer"]), heavy) as h:
        h.loop.say("plan my week", deep=True)
        await h.events.until(lambda: h.events.states == [LISTENING, ROUTING, OFFLOADED, IDLE])
        assert h.events.replies == []

        # The loop stays responsive while the heavy task runs.
        h.loop.say("what time is it")
        await h.events.until_idle_after(1)
        assert h.events.replies[0].text == "quick answer"

        heavy.gate.set()
        await h.events.until_idle_after(2)
        assert h.events.replies[1] == ReplyText(text="heavy answer", done=True, degraded=False)
        assert h.sink.played[-1] == b"heavy answer"
        assert h.events.states[-2:] == [SPEAKING, IDLE]
        assert heavy.prompts[0] == [
            {"role": "system", "content": DEFAULT_SYSTEM_PROMPT},
            {"role": "user", "content": "plan my week"},
        ]
        assert ("assistant", "heavy answer") in await h.memory()


async def test_heavy_failure_degrades_to_the_local_model() -> None:
    async with running(ScriptLLM(["local answer"]), FailingLLM()) as h:
        h.loop.say("plan my week", deep=True)
        await h.events.until_idle_after(1)

        assert h.events.replies == [ReplyText(text="local answer", done=True, degraded=True)]
        assert h.sink.played == [b"local answer"]


async def test_heavy_result_waits_while_the_user_is_talking() -> None:
    heavy = GatedLLM()
    async with running(ScriptLLM(), heavy) as h:
        h.loop.say("plan my week", deep=True)
        await h.events.until(lambda: h.events.states[-1:] == [IDLE])
        h.loop.submit(Wake())
        await h.events.until(lambda: h.events.states[-1:] == [LISTENING])

        heavy.gate.set()
        await h.handles[0]  # the result is in the inbox now; the user is still talking
        h.loop.submit(Cancel())
        await h.events.until_idle_after(1)

        assert h.events.states[-4:] == [LISTENING, IDLE, SPEAKING, IDLE]
        assert h.events.replies[0].text == "heavy answer"


async def test_barge_in_interrupts_speech_and_the_reply() -> None:
    llm = ScriptLLM(["First sentence. ", "never"], ["Second."], gates={"never"})
    sink = Sink(hold=True)
    async with running(llm, sink=sink) as h:
        h.loop.say("one")
        await sink.until_played(b"First sentence.")

        h.loop.say("two")
        await h.events.until(lambda: len(h.events.replies) == 1)

        assert llm.cancelled
        assert sink.stops >= 1
        assert h.events.states == [LISTENING, ROUTING, SPEAKING, LISTENING, ROUTING, SPEAKING]
        assert h.events.replies == [ReplyText(text="Second.", done=True)]
        await sink.until_played(b"Second.")
        # The interrupted reply is not remembered.
        assert await h.memory() == [("user", "one"), ("user", "two"), ("assistant", "Second.")]


async def test_memory_is_persisted_and_used_as_context() -> None:
    llm = ScriptLLM(["Hi Ada."], ["Your name is Ada."])
    async with running(llm) as h:
        h.loop.say("my name is Ada")
        await h.events.until_idle_after(1)
        h.loop.say("what is my name")
        await h.events.until_idle_after(2)

        assert llm.prompts[1] == [
            {"role": "system", "content": DEFAULT_SYSTEM_PROMPT},
            {"role": "user", "content": "my name is Ada"},
            {"role": "assistant", "content": "Hi Ada."},
            {"role": "user", "content": "what is my name"},
        ]
        assert await h.memory() == [
            ("user", "my name is Ada"),
            ("assistant", "Hi Ada."),
            ("user", "what is my name"),
            ("assistant", "Your name is Ada."),
        ]


async def test_local_failure_says_sorry_and_is_not_remembered() -> None:
    async with running(FailingLLM()) as h:
        h.loop.say("hi")
        await h.events.until_idle_after(1)

        assert h.events.replies == [ReplyText(text=SORRY, done=True)]
        assert h.sink.played == [SORRY.encode()]
        assert await h.memory() == [("user", "hi")]


async def test_offloads_are_bounded_and_the_overflow_is_told_busy() -> None:
    heavy = GatedLLM()
    async with running(ScriptLLM(), heavy, max_offloads=1) as h:
        h.loop.say("plan my week", deep=True)
        await h.events.until(lambda: h.events.states[-1:] == [IDLE])
        h.loop.say("and my month", deep=True)
        await h.events.until_idle_after(1)

        assert len(h.handles) == 1  # the second heavy task was never started
        assert h.events.replies == [ReplyText(text=BUSY, done=True)]
        assert b" ".join(h.sink.played) == BUSY.encode()  # spoken sentence by sentence
        assert ("assistant", BUSY) not in await h.memory()

        # Once the first result has been spoken, heavy work is accepted again.
        heavy.gate.set()
        await h.events.until_idle_after(2)
        assert h.events.replies[1].text == "heavy answer"
        h.loop.say("and my year", deep=True)
        await h.events.until(lambda: len(h.handles) == 2)


async def test_input_is_bounded_and_the_overflow_raises_busy() -> None:
    async with running(ScriptLLM()) as h:
        # Not started, so nothing drains its inbox: the bound is what stops the flood.
        idle = VoiceLoop(
            h.router, SpeechQueue(TextTTS(), Sink()), MockSTT(), h.state.memory, max_inputs=2
        )
        idle.say("one")
        idle.say("two")
        with pytest.raises(LoopBusy):
            idle.say("three")
        await idle.aclose()


async def test_reply_with_dropped_chunks_is_not_claimed_spoken() -> None:
    sink = Sink(hold=True)  # the first chunk plays and holds; later ones pile up
    llm = ScriptLLM(["One. ", "Two. ", "Three. ", "Four. ", "Five."])
    async with running(llm, sink=sink, max_pending=1) as h:
        h.loop.say("count")
        await h.events.until(lambda: any(r.done for r in h.events.replies))
        final = [r for r in h.events.replies if r.done][-1]
        assert final.text == "One. Two. Three. Four. Five."
        assert final.spoken is False  # some chunks never reached the speech queue


async def test_reply_refused_by_the_speech_queue_is_not_claimed_spoken() -> None:
    heavy = GatedLLM()
    sink = Sink(hold=True)
    async with running(ScriptLLM(["Hot answer."]), heavy, sink=sink, max_turns=1) as h:
        h.loop.say("plan my week", deep=True)
        await h.events.until(lambda: h.events.states[-1:] == [IDLE])
        h.loop.say("hi")  # its speech holds the only speech turn
        await sink.until_played(b"Hot answer.")
        await h.events.until(lambda: len(h.events.replies) == 1)

        heavy.gate.set()
        await h.events.until(lambda: len(h.events.replies) == 2)

        heavy_reply = h.events.replies[1]
        assert heavy_reply == ReplyText(text="heavy answer", done=True, spoken=False)
        assert h.sink.played == [b"Hot answer."]
        # Shown and remembered, just not said.
        assert ("assistant", "heavy answer") in await h.memory()


async def test_partial_reply_is_remembered_when_the_stream_fails() -> None:
    async with running(PartialLLM()) as h:
        h.loop.say("hi")
        await h.events.until_idle_after(1)

        assert h.events.replies == [ReplyText(text="First part. ", done=True)]
        assert h.sink.played == [b"First part."]
        assert await h.memory() == [("user", "hi"), ("assistant", "First part. ")]


async def test_hot_reply_that_cannot_be_stored_still_completes_once() -> None:
    async with running(ScriptLLM(["Hello."]), memory=BrokenReplyMemory) as h:
        h.loop.say("hi")
        await h.events.until_idle_after(1)
        h.loop.say("again")  # the loop is still responsive
        await h.events.until_idle_after(2)

        # One done frame per turn (no extra SORRY), and memory is best-effort.
        assert h.events.replies == [ReplyText(text="Hello.", done=True)] * 2
        assert await h.memory() == [("user", "hi"), ("user", "again")]


async def test_offloaded_reply_that_cannot_be_stored_still_completes() -> None:
    heavy = GatedLLM()
    async with running(ScriptLLM(), heavy, memory=BrokenReplyMemory) as h:
        h.loop.say("plan my week", deep=True)
        await h.events.until(lambda: h.events.states[-1:] == [IDLE])
        heavy.gate.set()
        await h.events.until_idle_after(1)

        assert h.events.replies == [ReplyText(text="heavy answer", done=True)]
        assert h.events.states[-2:] == [SPEAKING, IDLE]


async def test_reply_whose_speech_already_failed_is_not_claimed_spoken() -> None:
    llm = ScriptLLM(["One. ", "Two."], gates={"Two."})
    async with running(llm, tts=FailingTTS()) as h:
        h.loop.say("count")
        async with asyncio.timeout(2.0):  # "One." failed in TTS while "Two." is held
            while not h.speech.failed:
                await asyncio.sleep(0)
        llm.release("Two.")
        await h.events.until_idle_after(1)

        assert h.events.replies == [ReplyText(text="One. Two.", done=True, spoken=False)]


async def test_only_the_actor_changes_the_state() -> None:
    heavy = GatedLLM()
    heavy.gate.set()
    async with running(ScriptLLM(["a. ", "b."]), heavy, stt=MockSTT(" ")) as h:
        callers: list[bool] = []
        set_state = h.loop._set

        def spy(state: LoopState, **kwargs: Any) -> None:
            callers.append(asyncio.current_task() is h.loop._runner)
            set_state(state, **kwargs)

        h.loop._set = spy  # type: ignore[method-assign]
        h.loop.say("hot")
        await h.events.until_idle_after(1)
        h.loop.say("heavy", deep=True)
        await h.events.until_idle_after(2)
        h.loop.submit(Utterance(audio=b"noise"))  # empty transcript
        await h.events.until(lambda: h.events.states[-3:] == [LISTENING, ROUTING, IDLE])

        assert callers and all(callers)


async def test_barge_in_drops_the_stale_turns_events() -> None:
    llm = ScriptLLM(["one. ", "two. ", "three."])
    async with running(llm) as h:

        def barge_in(event: LoopEvent) -> None:
            if event == Transcript("hi"):  # the turn is running: cut in right away
                h.loop.submit(Wake())
                h.loop.submit(Cancel())

        h.loop.subscribe(barge_in)
        h.loop.say("hi")
        await h.events.until(lambda: h.loop.state is IDLE and len(h.events.states) >= 4)
        await asyncio.sleep(0)  # let anything stale surface

        events = h.events.events
        assert events[:3] == [StateChanged(LISTENING), StateChanged(ROUTING), Transcript("hi")]
        # After the barge-in nothing of the old turn leaks out, in any order.
        assert events[3:] == [StateChanged(LISTENING), StateChanged(IDLE)]


def test_hot_context_is_trimmed_oldest_first() -> None:
    history: list[ChatMessage] = [
        {"role": "user", "content": "a" * 10},
        {"role": "assistant", "content": "b" * 10},
        {"role": "user", "content": "c" * 10},
    ]
    assert _fit(history, 20) == history[1:]
    assert _fit(history, 5) == history[2:]  # the new utterance always stays
    assert _fit(history, 30) == history


# ---- trace ids (docs/logging.md) -------------------------------------------------------


async def test_each_turn_has_one_trace_id_on_all_its_events(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO", logger="jarvis_agent.loop.voice")
    async with running(ScriptLLM(["ok"]), stt=MockSTT("hi")) as h:
        h.loop.submit(Wake())  # the wake word starts the turn; its utterance continues it
        h.loop.submit(Utterance(audio=b"voice"))
        await h.events.until_idle_after(1)
        h.loop.say("again", trace_id="f" * 32)  # a say request brings its own id
        await h.events.until_idle_after(2)

    end = h.events.events.index(StateChanged(IDLE)) + 1  # the first turn ends at Idle
    first, second = h.events.events[:end], h.events.events[end:]
    assert {e.trace_id for e in second} == {"f" * 32}
    (trace_id,) = {e.trace_id for e in first}
    assert trace_id is not None and len(trace_id) == 32 and trace_id != "f" * 32
    started = [r for r in caplog.records if r.getMessage() == "turn started"]
    assert [r.attributes for r in started] == [
        {"trace_id": trace_id, "source": "wake_word"},
        {"trace_id": "f" * 32, "source": "say"},
    ]
    finished = [r.attributes for r in caplog.records if r.getMessage() == "turn finished"]
    assert [f["outcome"] for f in finished] == ["done", "done"]
    assert all(isinstance(f["duration_ms"], int) for f in finished)


# ---- continuing a cut-off turn (#294) ----------------------------------------------------


class ScriptSTT:
    """Transcribes each audio clip to its text in ``texts``. A clip in ``gates`` blocks the
    first time it is transcribed (STT still running), until the turn is cancelled."""

    def __init__(self, texts: dict[bytes, str], gates: set[bytes] | None = None) -> None:
        self.texts = texts
        self.gates = set(gates or ())
        self.calls: list[bytes] = []

    async def transcribe(self, audio: bytes, *, audio_format: str = "wav") -> str:
        self.calls.append(audio)
        if audio in self.gates:
            self.gates.discard(audio)
            await asyncio.Event().wait()  # until cancelled by the barge-in
        return self.texts[audio]


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


WEATHER = {b"p1": "what's the weather", b"p2": "in Paris tomorrow"}
JOINED = "what's the weather in Paris tomorrow"


@asynccontextmanager
async def cut_off(
    stt: ScriptSTT | None = None, *, speaking: bool = True
) -> AsyncIterator[tuple[Harness, ScriptLLM, Clock]]:
    """A voice turn ("what's the weather") ended early by the VAD: its reply is being
    spoken (``speaking``), or its STT is still running."""
    if speaking:
        llm = ScriptLLM(["Where? ", "never"], ["Sunny in Paris."], gates={"never"})
    else:
        llm = ScriptLLM(["Sunny in Paris."])
    sink = Sink(hold=True)
    clock = Clock()
    async with running(llm, sink=sink, stt=stt or ScriptSTT(WEATHER), clock=clock) as h:
        h.loop.submit(Wake())
        h.loop.submit(Utterance(audio=b"p1"))
        if speaking:
            await sink.until_played(b"Where?")
        else:
            await h.events.until(lambda: h.loop.state is ROUTING)
        yield h, llm, clock


async def _press_and_say(h: Harness, audio: bytes, replies: int = 1) -> None:
    h.loop.submit(Wake())
    h.loop.submit(Utterance(audio=audio))
    await h.events.until(lambda: len(h.events.replies) >= replies)


def _transcripts(h: Harness) -> list[str]:
    return [e.text for e in h.events.events if isinstance(e, Transcript)]


async def test_a_press_soon_after_a_cut_off_continues_the_turn(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("INFO", logger="jarvis_agent.loop.voice")
    async with cut_off() as (h, llm, clock):
        clock.now += 5.9  # inside the 6 s window
        await _press_and_say(h, b"p2")

        assert llm.cancelled  # the reply to the cut-off part was dropped
        assert _transcripts(h) == ["what's the weather", JOINED]  # the app shows the last
        assert llm.prompts[1][-1] == {"role": "user", "content": JOINED}
        assert h.events.replies == [ReplyText(text="Sunny in Paris.", done=True)]
        assert await h.memory() == [("user", JOINED), ("assistant", "Sunny in Paris.")]
    finished = [r.attributes for r in caplog.records if r.getMessage() == "turn finished"]
    assert finished[0]["outcome"] == "continued"
    started = [r.attributes for r in caplog.records if r.getMessage() == "turn started"]
    assert started[1]["source"] == "continuation"
    assert started[1]["continues"] == started[0]["trace_id"]


async def test_a_press_at_the_window_edge_starts_a_new_turn() -> None:
    async with cut_off() as (h, llm, clock):
        clock.now += 6.0
        await _press_and_say(h, b"p2")

        assert _transcripts(h) == ["what's the weather", "in Paris tomorrow"]
        assert llm.prompts[1][-1] == {"role": "user", "content": "in Paris tomorrow"}
        # A new turn keeps the earlier one as context.
        assert await h.memory() == [
            ("user", "what's the weather"),
            ("user", "in Paris tomorrow"),
            ("assistant", "Sunny in Paris."),
        ]


async def test_a_turn_cut_during_stt_is_transcribed_again() -> None:
    stt = ScriptSTT(WEATHER, gates={b"p1"})
    async with cut_off(stt, speaking=False) as (h, llm, clock):
        clock.now += 1
        await _press_and_say(h, b"p2")

        assert stt.calls.count(b"p1") == 2  # cut by the barge-in, then again for the join
        assert _transcripts(h) == [JOINED]
        assert llm.prompts[0][-1] == {"role": "user", "content": JOINED}
        assert await h.memory() == [("user", JOINED), ("assistant", "Sunny in Paris.")]


async def test_a_press_after_the_reply_was_heard_starts_a_new_turn() -> None:
    llm = ScriptLLM(["It's sunny."], ["Paris too."])
    async with running(llm, stt=ScriptSTT(WEATHER), clock=Clock()) as h:
        h.loop.submit(Wake())
        h.loop.submit(Utterance(audio=b"p1"))
        await h.events.until_idle_after(1)
        await _press_and_say(h, b"p2", replies=2)

        assert llm.prompts[1][-1] == {"role": "user", "content": "in Paris tomorrow"}
        assert len(await h.memory()) == 4  # both exchanges stay


async def test_a_typed_say_is_never_taken_for_the_voice_turn() -> None:
    # A typed say cuts the voice turn while its STT runs; a press then starts a new turn,
    # never "<typed text> in Paris tomorrow" (#305).
    stt = ScriptSTT(WEATHER, gates={b"p1"})
    async with cut_off(stt, speaking=False) as (h, llm, clock):
        h.loop.say("remind me at five")
        await h.events.until(lambda: len(h.events.replies) == 1)
        await _press_and_say(h, b"p2", replies=2)

        assert _transcripts(h) == ["remind me at five", "in Paris tomorrow"]


async def test_a_second_press_while_listening_keeps_the_continuation() -> None:
    async with cut_off() as (h, llm, clock):
        clock.now += 1
        h.loop.submit(Wake())
        await h.events.until(lambda: h.loop.state is LISTENING)
        clock.now += 10  # the window counts to the first press, not to the utterance
        await _press_and_say(h, b"p2")

        assert llm.prompts[1][-1] == {"role": "user", "content": JOINED}


async def test_a_continuation_with_nothing_said_goes_idle() -> None:
    async with cut_off() as (h, llm, clock):
        h.loop.submit(Wake())
        h.loop.submit(Cancel())
        await h.events.until(lambda: h.loop.state is IDLE)
        await _press_and_say(h, b"p2")  # the cut-off turn is gone: a new turn

        assert llm.prompts[1][-1] == {"role": "user", "content": "in Paris tomorrow"}


async def test_continuation_can_be_turned_off() -> None:
    llm = ScriptLLM(["Where? ", "never"], ["ok"], gates={"never"})
    sink = Sink(hold=True)
    async with running(
        llm, sink=sink, stt=ScriptSTT(WEATHER), clock=Clock(), continue_window_s=0
    ) as h:
        h.loop.submit(Wake())
        h.loop.submit(Utterance(audio=b"p1"))
        await sink.until_played(b"Where?")
        await _press_and_say(h, b"p2")

        assert llm.prompts[1][-1] == {"role": "user", "content": "in Paris tomorrow"}
