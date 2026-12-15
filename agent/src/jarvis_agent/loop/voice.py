"""The voice loop: one actor task owns the state machine of docs/state-machine.md.

Every input (source events, finished turns, offloaded results, finished speech) goes
through one inbox and is handled in order, so state changes never race: only the actor
changes the state or emits events. The slow parts run beside it and report back through
the inbox:

- the *turn* task: STT, memory, routing, then streaming the local LLM into the
  ``SpeechQueue`` (hot) or asking the actor to offload (heavy). It posts its state changes
  and UI events tagged with its generation; the actor applies them in order and drops
  those of a turn superseded by a barge-in. A barge-in also cancels it.
- offloaded heavy tasks: their reply is spoken once no turn is being produced and the user
  is not mid-utterance, queued behind any speech still playing. At most ``max_offloads``
  are in flight (running or waiting to be spoken); past that, Jarvis says ``BUSY``.
- speech watchers: Speaking -> Idle once the queue has played everything.

A ``done`` event means the reply is complete: shown, and handed to the ``SpeechQueue``.
It says ``spoken=False`` if the queue refused the turn or dropped a chunk of it, or TTS or
playback of part of it had already failed by then; speech runs on after ``done``, so later
failures are only logged. Memory is best-effort: a store failure is logged and the reply
still completes (and ``done`` is still sent).

Each turn runs under a trace id (docs/logging.md): started by a ``Wake`` (continued by its
utterance) or an utterance, logged as ``turn started`` / ``turn finished`` and stamped on
every event of the turn. An offloaded reply is spoken later under its original id.

Each turn is also a ``turn`` span (``jarvis_agent.tracing``) with child spans for its
stages (``stt``, ``route``, ``llm``; the speech queue adds ``tts`` and ``playback``).

Tool calling (#128, ADR 0019): with a ``ToolRegistry``, the hot-path LLM is offered its
tools. The calls it makes run in the turn task (one ``tool`` span each) and their results go
back to it, for at most ``max_tool_rounds`` rounds (an ``llm`` span each); then it must
answer in words. The fixed phrases of ``jarvis_agent.commands`` stay the fast path, before
the model. So is "note that ..." (#351), saved through the ``Brain`` if there is one.

Continuing a cut-off turn (#294): the loop keeps the last voice turn (``_Heard``: its
utterance, when it ended, and, written by that turn's own task, its transcript and memory
turns). A ``Wake`` while that turn's reply is routed or spoken, less than
``continue_window_s`` after it ended, barges in (outcome ``continued``) and the next voice
utterance is joined to it: one transcript (a ``join`` span; the earlier part is
re-transcribed if its STT was cut), routed once, replacing the earlier turn in memory.
"""

import asyncio
import collections
import contextlib
import dataclasses
import logging
import time
from collections.abc import AsyncIterator, Callable, Coroutine
from dataclasses import dataclass, field
from typing import Any, cast

from jarvis_agent import commands, tracing
from jarvis_agent.backends import LLM, STT, BackendError, ChatMessage, ToolCall, ToolLLM
from jarvis_agent.brain import Brain, LooksSecret, Taken, note_request
from jarvis_agent.logs import (
    TRACE,
    current_trace_id,
    kv,
    new_trace_id,
    reset_trace_id,
    set_trace_id,
)
from jarvis_agent.loop.events import (
    Command,
    LoopEvent,
    LoopState,
    ReplyText,
    StateChanged,
    Transcript,
)
from jarvis_agent.loop.source import AudioSource, Cancel, SourceEvent, Utterance, Wake
from jarvis_agent.routing import Provider, Reply, Route, Router, Task
from jarvis_agent.screens import AppScreens
from jarvis_agent.speech import SpeechQueue
from jarvis_agent.store import ConversationMemory, StoreError, Turn
from jarvis_agent.tools import TOOL_HINT, ToolContext, ToolRegistry

log = logging.getLogger(__name__)

DEFAULT_SYSTEM_PROMPT = (
    "You are Jarvis, a handheld assistant. Your replies are spoken aloud: keep them short, "
    "plain and conversational."
)
CONTEXT_TURNS = 10  # recent conversation turns sent to the LLM
MAX_OFFLOADS = 4  # heavy tasks running or waiting to be spoken
MAX_INPUTS = 32  # utterances/wakes queued but not yet handled
CONTINUE_WINDOW_S = 6.0  # a press this soon after a voice turn ended continues it (#294)
MAX_TOOL_ROUNDS = 2  # model turns that may call tools before it must answer (#128)


class LoopBusy(Exception):
    """Too much input is already waiting; the caller should tell the user to retry."""


SORRY = "Sorry, I can't answer that right now."
BUSY = "I'm still working on your earlier requests. Please ask again in a moment."
NOTED = "Noted."
NOT_NOTED = "Sorry, I couldn't save that note."
NOT_NOTED_SECRET = "That sounds like a password or a key, so I didn't save it."
DONE = "Done."  # a tool ran and the model said nothing


@dataclass(frozen=True)
class _TurnDone:
    generation: int
    speech_turn: int | None  # the speech turn it produced, if any


@dataclass(frozen=True)
class _FromTurn:
    """A state change or UI event from the turn task, applied by the actor."""

    generation: int
    event: LoopEvent


@dataclass(frozen=True)
class _Offload:
    """The turn task routed heavy: the actor dispatches it (or says it is busy)."""

    generation: int
    messages: list[ChatMessage]


@dataclass(frozen=True)
class _Offloaded:
    handle: asyncio.Task[Reply]
    trace_id: str | None


@dataclass(frozen=True)
class _Trace:
    """The turn the actor is in: its trace id, when it started (monotonic) and its span."""

    trace_id: str
    started: float
    span: tracing.Span = tracing.NOOP


@dataclass(frozen=True)
class _SpeechDone:
    pass


@dataclass
class _Heard:
    """A voice turn that a re-press may continue (#294). The actor creates it; only that
    turn's task fills in ``transcript`` (the whole turn's, joined) and ``memory_ids``, so a
    transcript is never taken from another turn (a typed ``say``)."""

    utterance: Utterance
    generation: int
    ended_at: float  # the loop's clock when the utterance (the turn boundary) arrived
    trace_id: str | None
    previous: _Heard | None = None  # the turn this one continues
    transcript: str | None = None  # None until its STT returns
    memory_ids: list[int] = field(default_factory=list)
    note: asyncio.Task[Taken] | None = None  # the note it saved (#351)
    continuable: bool = True  # False once it ran an app command or other speech followed

    def all_memory_ids(self) -> list[int]:
        earlier = self.previous.all_memory_ids() if self.previous else []
        return earlier + self.memory_ids

    def all_notes(self) -> list[asyncio.Task[Taken]]:
        earlier = self.previous.all_notes() if self.previous else []
        return earlier + ([self.note] if self.note is not None else [])


type _Message = SourceEvent | _TurnDone | _FromTurn | _Offload | _Offloaded | _SpeechDone
type Listener = Callable[[LoopEvent], None]


class VoiceLoop:
    """Drives Idle -> Listening -> Routing -> Speaking / Offloaded; see the module docstring.

    Conversation turns are appended to ``memory``; the last ``context_turns`` of them are the
    LLM context (for the hot path also trimmed to the routing policy's ``max_hot_chars``).
    At most ``max_offloads`` heavy tasks are in flight (running, or finished and waiting to
    be spoken); a heavy utterance past that gets the spoken ``BUSY`` reply instead.
    """

    def __init__(
        self,
        router: Router,
        speech: SpeechQueue,
        stt: STT,
        memory: ConversationMemory,
        *,
        system_prompt: str = DEFAULT_SYSTEM_PROMPT,
        context_turns: int = CONTEXT_TURNS,
        max_offloads: int = MAX_OFFLOADS,
        max_inputs: int = MAX_INPUTS,
        continue_window_s: float = CONTINUE_WINDOW_S,
        clock: Callable[[], float] = time.monotonic,
        tools: ToolRegistry | None = None,
        max_tool_rounds: int = MAX_TOOL_ROUNDS,
        brain: Brain | None = None,
    ) -> None:
        if max_offloads < 1:
            raise ValueError("max_offloads must be >= 1")
        if max_inputs < 1:
            raise ValueError("max_inputs must be >= 1")
        if max_tool_rounds < 1:
            raise ValueError("max_tool_rounds must be >= 1")
        self._router = router
        self._speech = speech
        self._stt = stt
        self._memory = memory
        self._system_prompt = system_prompt
        self._context_turns = context_turns
        self._max_offloads = max_offloads
        self._offloads = 0  # dispatched and not yet spoken (running or in _ready)
        self._max_inputs = max_inputs
        self._inputs = 0  # input events queued in _inbox, not yet handled
        self._continue_window_s = continue_window_s
        self._clock = clock
        self._heard: _Heard | None = None  # the last turn, if it was a voice turn
        self._continuing: _Heard | None = None  # the turn the next utterance continues
        self._tools = tools  # None = tool calling off (ADR 0019)
        self._max_tool_rounds = max_tool_rounds
        self._brain = brain  # None = "note that ..." goes to the model like anything else
        self._tools_refused = False  # the LLM server rejected ``tools``: stop offering them
        self.screens = AppScreens()  # what the connected apps can show (#144)

        self._inbox: asyncio.Queue[_Message] = asyncio.Queue()
        self._state = LoopState.IDLE
        self._generation = 0  # bumped by every barge-in: older turns are stale
        self._turn: asyncio.Task[None] | None = None
        # Finished heavy replies (None = failed) with their turn's trace id.
        self._ready: collections.deque[tuple[Reply | None, str | None]] = collections.deque()
        self._trace: _Trace | None = None
        self._listeners: list[Listener] = []
        self._runner: asyncio.Task[None] | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._saving: set[asyncio.Task[Taken]] = set()  # notes being written; never cancelled

    # ---- public ------------------------------------------------------------------------

    @property
    def state(self) -> LoopState:
        return self._state

    @property
    def busy(self) -> bool:
        """True when ``submit`` would raise ``LoopBusy``."""
        return self._inputs >= self._max_inputs

    def start(self) -> None:
        if self._runner is not None:
            raise RuntimeError("VoiceLoop already started")
        self._runner = asyncio.create_task(self._run(), name="voice-loop")

    async def aclose(self) -> None:
        """Stop the loop, the current turn and any attached sources. Idempotent."""
        tasks = [task for task in (self._runner, self._turn) if task is not None]
        tasks += self._tasks
        self._runner, self._turn = None, None
        self._tasks.clear()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, *self._saving, return_exceptions=True)

    def submit(self, event: SourceEvent) -> None:
        """Feed one input event (never blocks). Raises ``LoopBusy`` when ``max_inputs``
        events are already waiting: input is bounded, internal messages are not."""
        if self._inputs >= self._max_inputs:
            raise LoopBusy(f"{self._inputs} inputs already waiting")
        self._inputs += 1
        self._inbox.put_nowait(event)

    def say(self, text: str, *, deep: bool = False, trace_id: str | None = None) -> None:
        """Text input: a complete utterance, as if spoken (under ``trace_id``, if given)."""
        self.submit(Utterance(text=text, deep=deep, trace_id=trace_id))

    def attach(self, source: AudioSource) -> None:
        """Consume ``source`` in the background until it ends or the loop closes."""
        self._spawn(self._pump(source), "voice-source")

    def subscribe(self, listener: Listener) -> Callable[[], None]:
        """Call ``listener`` (synchronously; it must not block) with every ``LoopEvent``.
        Returns the unsubscribe function."""
        self._listeners.append(listener)

        def unsubscribe() -> None:
            with contextlib.suppress(ValueError):
                self._listeners.remove(listener)

        return unsubscribe

    # ---- the actor ---------------------------------------------------------------------

    async def _run(self) -> None:
        while True:
            message = await self._inbox.get()
            if isinstance(message, (Wake, Cancel, Utterance)):
                self._inputs -= 1
            try:
                await self._handle(message)
                await self._speak_ready()
            except Exception:
                log.exception(
                    "failed to handle a message", extra=kv(message=type(message).__name__)
                )

    async def _handle(self, message: _Message) -> None:
        match message:
            case Wake():
                if self._state is LoopState.LISTENING:
                    continued = self._continuing  # a second wake keeps what it continues
                else:
                    continued = self._continuable()
                await self._barge_in(outcome="continued" if continued else "barged_in")
                self._continuing = continued
                if continued is not None:
                    self._begin(new_trace_id(), "continuation", continues=continued.trace_id)
                else:
                    self._begin(message.trace_id or new_trace_id(), "wake_word")
                self._set(LoopState.LISTENING)
            case Cancel():
                if self._state is LoopState.LISTENING:
                    self._continuing = None
                    self._set(LoopState.IDLE, outcome="cancelled")
            case Utterance():
                # The utterance after a wake word continues that turn.
                woken = self._state is LoopState.LISTENING and message.trace_id is None
                continued = self._continuing if woken and message.audio is not None else None
                self._continuing = None
                await self._barge_in(keep=woken)
                if not (woken and self._trace):
                    source = "voice" if message.audio is not None else "say"
                    self._begin(message.trace_id or new_trace_id(), source)
                self._set(LoopState.LISTENING)
                self._set(LoopState.ROUTING)  # the utterance is the turn boundary
                heard = None
                if message.audio is not None:
                    trace_id = self._trace.trace_id if self._trace else None
                    heard = _Heard(message, self._generation, self._clock(), trace_id, continued)
                self._heard = heard
                self._turn = asyncio.create_task(
                    self._reply(message, self._generation, heard), name="voice-turn"
                )
            case _FromTurn(generation, event):
                if generation != self._generation:
                    return  # superseded by a barge-in
                if isinstance(event, StateChanged):
                    self._set(event.state)
                else:
                    self._emit(event)
            case _Offload(generation, messages):
                if generation == self._generation:
                    self._offload(messages)
            case _TurnDone(generation, speech_turn):
                if generation != self._generation:
                    return  # superseded by a barge-in
                self._turn = None
                if speech_turn is not None:
                    self._watch(speech_turn)
                self._idle_if_silent()
            case _Offloaded(handle):
                if handle.cancelled():
                    self._offloads -= 1
                elif (error := handle.exception()) is not None:
                    token = set_trace_id(message.trace_id)
                    try:
                        log.error("offloaded task failed", exc_info=error)
                    finally:
                        reset_trace_id(token)
                    self._ready.append((None, message.trace_id))
                else:
                    self._ready.append((handle.result(), message.trace_id))
            case _SpeechDone():
                self._idle_if_silent()

    def _continuable(self) -> _Heard | None:
        """The voice turn a ``Wake`` now would continue: the current turn, still routing or
        speaking its reply, which ended less than ``continue_window_s`` ago."""
        heard = self._heard
        if (
            heard is None
            or not heard.continuable
            or heard.generation != self._generation
            or self._state not in (LoopState.ROUTING, LoopState.SPEAKING)
        ):
            return None
        elapsed = self._clock() - heard.ended_at
        if elapsed >= self._continue_window_s:
            log.debug("too late to continue the turn", extra=kv(elapsed_ms=round(elapsed * 1000)))
            return None
        return heard

    def _idle_if_silent(self) -> None:
        """Speaking -> Idle once no turn is being produced and nothing is left to play."""
        if self._state is LoopState.SPEAKING and self._turn is None and not self._speech.speaking:
            self._set(LoopState.IDLE)

    def _offload(self, messages: list[ChatMessage]) -> None:
        """Routing -> Offloaded -> Idle: dispatch a heavy task, unless too many are in flight
        (then say so at once rather than pile up unbounded work)."""
        if self._offloads >= self._max_offloads:
            log.warning("heavy tasks in flight, refusing another", extra=kv(count=self._offloads))
            turn, spoken = self._say_turn(BUSY)
            self._set(LoopState.SPEAKING)
            self._emit(ReplyText(text=BUSY, done=True, spoken=spoken))
            self._watch(turn)
            return
        self._set(LoopState.OFFLOADED)
        self._offloads += 1
        handle = self._router.offload(Task(messages, route=Route.HEAVY))
        trace_id = self._trace.trace_id if self._trace else None
        handle.add_done_callback(lambda done: self._inbox.put_nowait(_Offloaded(done, trace_id)))
        self._set(LoopState.IDLE, outcome="offloaded")  # dispatched: the loop stays responsive

    async def _barge_in(self, *, keep: bool = False, outcome: str = "barged_in") -> None:
        """A new turn wins: drop the reply being produced and silence speech. The current
        turn's trace ends (``outcome``), unless ``keep`` (the utterance of a wake-word turn)."""
        if self._trace is not None and not keep:
            self._finish(outcome)
        self._generation += 1
        turn, self._turn = self._turn, None
        if turn is not None:
            turn.cancel()
            await asyncio.gather(turn, return_exceptions=True)
        if self._speech.speaking:
            await self._speech.interrupt()

    async def _speak_ready(self) -> None:
        """Offloaded -> Speaking: speak finished heavy replies, unless a turn is being
        produced or the user is talking (then they wait for the next chance)."""
        while (
            self._ready
            and self._turn is None
            and self._state not in (LoopState.LISTENING, LoopState.ROUTING)
        ):
            reply, trace_id = self._ready.popleft()
            self._offloads -= 1
            if self._heard is not None:  # other speech followed: a press is a new turn
                self._heard.continuable = False
            text, degraded = (SORRY, True) if reply is None else (reply.text, reply.degraded)
            if self._trace is None and trace_id is not None:
                # The loop is free: its turn resumes, and Speaking -> Idle finishes it.
                set_trace_id(trace_id)
                resumed = tracing.start_span("turn", parent=None, source="offloaded")
                tracing.activate(resumed)
                self._trace = _Trace(trace_id, time.monotonic(), resumed)
                turn, spoken = self._say_turn(text)  # queued behind speech still playing
            else:  # its speech must not show up in the current turn's trace
                token = tracing.activate(None)
                try:
                    turn, spoken = self._say_turn(text)
                finally:
                    tracing.reset(token)
            # Stamped with its own turn's id, not the one the loop may be in now.
            self._set(LoopState.SPEAKING, trace_id=trace_id)
            if reply is not None:
                await self._remember(text)
            done = ReplyText(text=text, done=True, degraded=degraded, spoken=spoken)
            self._emit(dataclasses.replace(done, trace_id=trace_id))
            token = set_trace_id(trace_id)
            try:
                log.info("offloaded reply spoken", extra=kv(chars=len(text), degraded=degraded))
            finally:
                reset_trace_id(token)
            self._watch(turn)

    # ---- one turn ----------------------------------------------------------------------

    async def _reply(self, utterance: Utterance, generation: int, heard: _Heard | None) -> None:
        """The turn task. It never changes the state itself: state changes and events go
        through the inbox (``_post``), so the actor applies them in order. ``heard``: this
        turn's record, if it is a voice turn (it fills in the transcript and memory ids)."""
        speech_turn: int | None = None
        try:
            if heard is not None and heard.previous is not None:
                text = await self._join(heard.previous, utterance)
            else:
                text = await self._transcribe(utterance)
            if heard is not None:
                heard.transcript = text
            if not text:
                log.debug("nothing was said")
                self._post(generation, StateChanged(LoopState.IDLE))  # nothing was said
            else:
                self._post(generation, Transcript(text))
                if (command := commands.request(text, self.screens.current)) is not None:
                    if heard is not None:
                        heard.continuable = False  # the app already ran it
                    speech_turn = self._command(generation, command)
                elif self._brain is not None and (note := note_request(text)) is not None:
                    speech_turn = await self._take_note(generation, self._brain, note, heard)
                else:
                    speech_turn = await self._answer(
                        generation, text, deep=utterance.deep, heard=heard
                    )
        except asyncio.CancelledError:
            raise
        except Exception:  # STT, store or no local LLM: say so rather than go silent
            log.error("turn failed", exc_info=True)
            speech_turn, spoken = self._say_turn(SORRY)
            self._post(generation, StateChanged(LoopState.SPEAKING))
            self._post(generation, ReplyText(text=SORRY, done=True, spoken=spoken))
        self._inbox.put_nowait(_TurnDone(generation, speech_turn))

    async def _answer(
        self, generation: int, text: str, *, deep: bool, heard: _Heard | None = None
    ) -> int | None:
        """Remember the utterance, route it, and answer it (hot) or offload it (heavy). A
        continued turn first replaces the turn it continues in memory."""
        if heard is not None and heard.previous is not None:
            await self._forget(heard.previous.all_memory_ids())
        user_turn = await self._memory.append("user", text)
        if heard is not None:
            heard.memory_ids.append(user_turn.id)
        # Route on the new utterance alone: a long conversation history must not push every
        # later turn onto the heavy route.
        user: list[ChatMessage] = [{"role": "user", "content": text}]
        with tracing.span("route", deep=deep) as span:
            route = self._router.route(Task(user, deep=deep))
            span.set(route=route.value)
        log.debug("routed", extra=kv(route=route.value, deep=deep))
        if route is Route.HEAVY:
            messages = await self._context(budget=None)
            self._inbox.put_nowait(_Offload(generation, messages))
            return None
        budget = self._router.policy.max_hot_chars
        return await self._stream(generation, await self._context(budget), heard)

    def _command(self, generation: int, request: commands.CommandRequest) -> int:
        """A fixed phrase asked the app to do something: confirm it, then send the command.
        INITIAL APPROACH (ADR 0013, #223): the model isn't asked, and the exchange isn't
        remembered, since it's control rather than conversation."""
        command = request.command
        log.info("app command", extra=kv(command=command.value, screen=request.screen or ""))
        reply = request.reply
        speech_turn, spoken = self._say_turn(reply)
        self._post(generation, StateChanged(LoopState.SPEAKING))
        self._post(generation, ReplyText(text=reply, done=True, spoken=spoken))
        self._post(generation, Command(command.value, request.screen))
        return speech_turn

    async def _take_note(
        self, generation: int, brain: Brain, note: str, heard: _Heard | None
    ) -> int:
        """Save "note that ..." to the vault and confirm it (#351). Like a command, it isn't
        remembered as conversation: the note is the memory."""
        turn = (current_trace_id() or "-")[:8]
        # Shielded: a barge-in mid-write must not lose the note, nor track of it.
        saving = asyncio.create_task(brain.take_note(note, turn=turn), name="take-note")
        self._saving.add(saving)
        saving.add_done_callback(self._saving.discard)
        if heard is not None:
            heard.note = saving
        try:
            await asyncio.shield(saving)
            reply = NOTED
            if heard is not None and heard.previous is not None:
                await self._replace_notes(heard.previous)
        except LooksSecret:
            reply = NOT_NOTED_SECRET
        except OSError:
            log.error("could not save the note", exc_info=True)
            reply = NOT_NOTED
        speech_turn, spoken = self._say_turn(reply)
        self._post(generation, StateChanged(LoopState.SPEAKING))
        self._post(generation, ReplyText(text=reply, done=True, spoken=spoken))
        return speech_turn

    async def _replace_notes(self, previous: _Heard) -> None:
        """A continued turn saved the whole note: drop the cut-off one(s) it starts with."""
        for taken in await asyncio.gather(*previous.all_notes(), return_exceptions=True):
            if isinstance(taken, Taken):
                try:
                    await asyncio.to_thread(taken.undo)
                except OSError:
                    log.warning("could not drop the cut-off note", exc_info=True)

    async def _join(self, previous: _Heard, utterance: Utterance) -> str:
        """A continued turn: the earlier part's transcript (re-transcribed if its STT was
        cut by the barge-in) and the new one, as one utterance."""
        with tracing.span("join", retranscribed=previous.transcript is None) as span:
            before, after = await asyncio.gather(
                self._text_of(previous), self._transcribe(utterance)
            )
            text = _joined(before, after)
            span.set(chars=len(text))
        log.info("turn continued", extra=kv(continues=previous.trace_id))
        return text

    async def _text_of(self, heard: _Heard) -> str:
        """A voice turn's whole transcript, transcribing it now if it isn't known yet."""
        if heard.transcript is not None:
            return heard.transcript
        if heard.previous is None:
            return await self._transcribe(heard.utterance)
        before, after = await asyncio.gather(
            self._text_of(heard.previous), self._transcribe(heard.utterance)
        )
        return _joined(before, after)

    async def _transcribe(self, utterance: Utterance) -> str:
        if utterance.text is not None:
            text = utterance.text.strip()
        else:
            assert utterance.audio is not None  # guaranteed by Utterance
            started = time.monotonic()
            audio, audio_format = utterance.audio, utterance.audio_format
            with tracing.span("stt", model=_model(self._stt)) as span:
                text = (await self._stt.transcribe(audio, audio_format=audio_format)).strip()
                span.set(chars=len(text))
            log.debug("transcribed", extra=kv(duration_ms=_ms_since(started), chars=len(text)))
        log.log(TRACE, "heard text", extra=kv(text=text))  # user text: TRACE only
        return text

    async def _stream(
        self, generation: int, messages: list[ChatMessage], heard: _Heard | None = None
    ) -> int:
        """Hot path: stream the local LLM into speech as it generates. With tools on, the
        model may call tools first (``_rounds``); its text is spoken as it comes, in every
        round."""
        provider = self._router.hot()
        llm = provider.backend
        assert llm is not None  # hot() only returns available providers
        turn, accepted = self._begin_turn()
        dropped = self._speech.dropped  # chunks the queue drops count as not spoken
        self._post(generation, StateChanged(LoopState.SPEAKING))
        parts: list[str] = []
        started = time.monotonic()
        ran_tools = False
        try:
            ran_tools = await self._rounds(generation, provider, messages, turn, parts, heard)
        except BackendError:
            log.error("local LLM failed", exc_info=True, extra=kv(chars=len("".join(parts))))
            if not parts:  # nothing said yet: apologise, and don't remember the apology
                self._speech.feed(turn, SORRY)
                self._speech.end_turn(turn)
                spoken = self._spoken(turn, accepted, dropped)
                self._post(generation, ReplyText(text=SORRY, done=True, spoken=spoken))
                return turn
            # Cut off mid-reply: what was already said is kept and remembered.
        if not parts and ran_tools:  # e.g. it minimized the window and said nothing
            self._say(generation, turn, parts, DONE)
        self._speech.end_turn(turn)
        spoken = self._spoken(turn, accepted, dropped)
        text = "".join(parts)
        log.debug("reply streamed", extra=kv(duration_ms=_ms_since(started), chars=len(text)))
        log.log(TRACE, "reply text", extra=kv(text=text))
        remembered = await self._remember(text)  # best-effort: done is sent even if it fails
        if heard is not None and remembered is not None:
            heard.memory_ids.append(remembered.id)
        self._post(generation, ReplyText(text=text, done=True, spoken=spoken))
        return turn

    async def _rounds(
        self,
        generation: int,
        provider: Provider[LLM],
        messages: list[ChatMessage],
        turn: int,
        parts: list[str],
        heard: _Heard | None,
    ) -> bool:
        """The model's rounds of one hot turn; returns whether any tool ran. Without tools
        (off, or a backend that can't take them) it is one plain stream. With tools, each
        round may call some: they run here, in the turn task, and their results (or errors)
        go back to the model. After ``max_tool_rounds`` rounds with calls, a last round
        without tools must answer in words."""
        llm = provider.backend
        assert llm is not None
        registry = self._tools if self._tools_usable(llm) else None
        if registry is None:
            await self._llm_round(generation, provider, messages, None, turn, parts)
            return False
        messages = _with_hint(messages, TOOL_HINT)
        context = self._tool_context(generation, heard)
        ran = False
        for round_ in range(self._max_tool_rounds + 1):
            offered = registry.specs(context) if round_ < self._max_tool_rounds else []
            said = len(parts)
            try:
                calls = await self._llm_round(generation, provider, messages, offered, turn, parts)
            except BackendError as exc:
                if exc.status_code != 400 or len(parts) > said or round_ > 0:
                    raise
                # The server refuses ``tools`` (a model without tool support): stop offering.
                log.warning("the LLM refused tools, answering without them", exc_info=True)
                self._tools_refused = True
                await self._llm_round(generation, provider, messages, None, turn, parts)
                return ran
            if not calls:
                return ran
            if not offered:
                log.warning("tool calls past the last round ignored", extra=kv(count=len(calls)))
                return ran
            text = "".join(parts[said:])
            messages = [
                *messages,
                {
                    "role": "assistant",
                    "content": text,
                    "tool_calls": [c.as_openai() for c in calls],
                },
            ]
            for call in calls:
                result = await registry.run(call, context)
                ran = True
                messages.append(
                    {"role": "tool", "tool_call_id": call.id, "content": result.content}
                )
        return ran

    async def _llm_round(
        self,
        generation: int,
        provider: Provider[LLM],
        messages: list[ChatMessage],
        tools: list[dict[str, Any]] | None,
        turn: int,
        parts: list[str],
    ) -> list[ToolCall]:
        """One model call, its text streamed into speech and the UI (appended to ``parts``);
        returns the tool calls it made. ``tools=None``: a plain ``stream``."""
        llm = provider.backend
        assert llm is not None
        said = len(parts)
        calls: list[ToolCall] = []
        started = time.monotonic()
        attributes: dict[str, Any] = {"provider": provider.name, "layer": provider.layer}
        if tools is not None:
            attributes["tools"] = len(tools)
        with tracing.span("llm", model=_model(llm), **attributes) as span:
            if tools is None:
                chunks: AsyncIterator[str | ToolCall] = llm.stream(messages)
            else:
                chunks = cast(ToolLLM, llm).stream_turn(messages, tools)
            try:
                async for chunk in chunks:
                    if isinstance(chunk, ToolCall):
                        calls.append(chunk)
                        continue
                    if len(parts) == said:
                        span.mark("first_token")
                        log.debug("first token", extra=kv(latency_ms=_ms_since(started)))
                        if parts and not parts[-1][-1:].isspace() and not chunk[:1].isspace():
                            chunk = " " + chunk  # a new round's text after an earlier one
                    self._say(generation, turn, parts, chunk)
            finally:
                span.set(chars=len("".join(parts[said:])))
                if calls:
                    span.set(tool_calls=len(calls))
        return calls

    def _say(self, generation: int, turn: int, parts: list[str], delta: str) -> None:
        parts.append(delta)
        self._speech.feed(turn, delta)
        self._post(generation, ReplyText(delta=delta))

    def _tools_usable(self, llm: object) -> bool:
        return (
            self._tools is not None
            and not self._tools_refused
            and callable(getattr(llm, "stream_turn", None))
        )

    def _tool_context(self, generation: int, heard: _Heard | None) -> ToolContext:
        """What this turn's tools may do: an app command goes out through the actor, so a
        barge-in drops it like any other event of the turn."""

        def send_command(command: commands.AppCommand, *, screen: str | None = None) -> None:
            log.info("app command", extra=kv(command=command.value, screen=screen or "", by="tool"))
            if heard is not None:
                heard.continuable = False  # the app already ran it
            self._post(generation, Command(command.value, screen))

        return ToolContext(send_command=send_command, screens=self.screens.current)

    async def _context(self, budget: int | None) -> list[ChatMessage]:
        """System prompt + the recent turns (the new utterance is the last one)."""
        turns = await self._memory.recent(self._context_turns)
        history: list[ChatMessage] = [{"role": t.role, "content": t.content} for t in turns]
        if budget is not None:
            history = _fit(history, budget)
        if not self._system_prompt:
            return history
        return [{"role": "system", "content": self._system_prompt}, *history]

    # ---- helpers -----------------------------------------------------------------------

    async def _remember(self, reply: str) -> Turn | None:
        """Store an assistant turn, best-effort: a store failure is logged and must not cut
        the reply short (stores raise ``StoreError``; ``SqliteStore`` wraps sqlite3 errors)."""
        try:
            return await self._memory.append("assistant", reply)
        except StoreError:
            log.error("could not store the reply", exc_info=True)
            return None

    async def _forget(self, ids: list[int]) -> None:
        """Drop a continued turn's memory, best-effort: if it fails, it stays as context."""
        try:
            await self._memory.forget(ids)
        except StoreError:
            log.error("could not forget the continued turn", exc_info=True)

    def _post(self, generation: int, event: LoopEvent) -> None:
        """From the turn task: have the actor apply ``event`` (see ``_FromTurn``)."""
        self._inbox.put_nowait(_FromTurn(generation, event))

    def _begin_turn(self) -> tuple[int, bool]:
        """``SpeechQueue.begin_turn`` plus whether it was accepted: past ``max_turns`` the
        queue refuses the turn (counting it in ``dropped_turns``) and ignores its text."""
        dropped = self._speech.dropped_turns
        turn = self._speech.begin_turn()
        return turn, self._speech.dropped_turns == dropped

    def _say_turn(self, text: str) -> tuple[int, bool]:
        """Speak ``text`` as its own turn; returns the turn id and ``spoken`` (``_spoken``)."""
        turn, accepted = self._begin_turn()
        dropped = self._speech.dropped
        self._speech.feed(turn, text)
        self._speech.end_turn(turn)
        return turn, self._spoken(turn, accepted, dropped)

    def _spoken(self, turn: int, accepted: bool, dropped: int) -> bool:
        """``spoken`` for a done frame, as known now: the turn was accepted, none of its
        chunks were dropped (``dropped`` = the queue's count when it began), and no TTS or
        playback of it has failed yet. Call it right after ``end_turn``, before awaiting:
        the turn is then still in flight, so ``has_failed`` still knows about it."""
        return accepted and self._speech.dropped == dropped and not self._speech.has_failed(turn)

    def _watch(self, speech_turn: int) -> None:
        async def watch() -> None:
            await self._speech.wait(speech_turn)
            self._inbox.put_nowait(_SpeechDone())

        self._spawn(watch(), "voice-speech-watch")

    async def _pump(self, source: AudioSource) -> None:
        async for event in source.events():
            try:
                self.submit(event)
            except LoopBusy:
                log.warning(
                    "input backlog full, dropped an event", extra=kv(event=type(event).__name__)
                )

    def _spawn(self, work: Coroutine[Any, Any, None], name: str) -> None:
        task = asyncio.create_task(work, name=name)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _begin(self, trace_id: str, source: str, **attributes: Any) -> None:
        """Start a turn's trace. The actor's context holds its id, so the turn task and
        offloaded work (created from it) log under it too."""
        set_trace_id(trace_id)
        span = tracing.start_span("turn", parent=None, source=source, **attributes)
        tracing.activate(span)
        self._trace = _Trace(trace_id, time.monotonic(), span)
        log.info("turn started", extra=kv(trace_id=trace_id, source=source, **attributes))

    def _finish(self, outcome: str) -> None:
        if self._trace is None:
            return
        duration_ms = _ms_since(self._trace.started)
        log.info("turn finished", extra=kv(duration_ms=duration_ms, outcome=outcome))
        self._trace.span.set(outcome=outcome)
        self._trace.span.end()
        self._trace = None
        set_trace_id(None)
        tracing.activate(None)

    def _set(self, state: LoopState, *, trace_id: str | None = None, outcome: str = "done") -> None:
        """Change the state. Back to Idle ends the current turn's trace (``outcome``), after
        its Idle event. ``trace_id`` stamps the event with another turn's id."""
        if state is not self._state:
            self._state = state
            self._emit(StateChanged(state, trace_id=trace_id))
        if state is LoopState.IDLE:
            self._finish(outcome)

    def _emit(self, event: LoopEvent) -> None:
        if event.trace_id is None and self._trace is not None:
            event = dataclasses.replace(event, trace_id=self._trace.trace_id)
        for listener in list(self._listeners):
            try:
                listener(event)
            except Exception:
                log.exception("listener failed")


def _model(backend: object) -> str:
    """The model a backend serves, for spans: its ``model``, else its class name."""
    return str(getattr(backend, "model", None) or type(backend).__name__)


def _with_hint(messages: list[ChatMessage], hint: str) -> list[ChatMessage]:
    """``messages`` with ``hint`` added to the system prompt (or as one, if there is none)."""
    if messages and messages[0]["role"] == "system":
        system: ChatMessage = {"role": "system", "content": f"{messages[0]['content']} {hint}"}
        return [system, *messages[1:]]
    return [{"role": "system", "content": hint}, *messages]


def _joined(*parts: str) -> str:
    return " ".join(part for part in parts if part)


def _ms_since(started: float) -> int:
    return round((time.monotonic() - started) * 1000)


def _fit(history: list[ChatMessage], budget: int) -> list[ChatMessage]:
    """Drop the oldest turns until the total fits ``budget`` chars (keeping the last one)."""
    total = sum(len(message["content"]) for message in history)
    start = 0
    while total > budget and start < len(history) - 1:
        total -= len(history[start]["content"])
        start += 1
    return history[start:]
