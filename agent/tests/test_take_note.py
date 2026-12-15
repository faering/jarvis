"""Saying "note that ..." to the voice loop (#351)."""

import asyncio
import threading
from pathlib import Path

import pytest
from test_loop import Clock, ScriptLLM, ScriptSTT, Sink, running

from jarvis_agent.brain import Brain, Taken
from jarvis_agent.loop import Transcript, Utterance, Wake

pytestmark = pytest.mark.anyio


def inbox(vault: Path) -> list[str]:
    return [p.read_text().split("\n\n")[1] for p in sorted((vault / "inbox").glob("*.md"))]


async def test_note_that_is_saved_without_the_model(brain: Brain, vault: Path) -> None:
    model = ScriptLLM(["should not be used"])
    async with running(model, brain=brain) as h:
        h.loop.say("Jarvis, note that the case needs a USB port.")
        await h.events.until_idle_after(1)
        assert [r.text for r in h.events.replies] == ["Noted."]
        assert model.prompts == []
        assert await h.memory() == []
    assert inbox(vault) == ["The case needs a USB port."]


async def test_without_a_brain_the_model_answers() -> None:
    async with running(ScriptLLM(["I can't."])) as h:
        h.loop.say("note that the case needs a USB port")
        await h.events.until_idle_after(1)
        assert [r.text for r in h.events.replies] == ["I can't."]


async def test_failures_are_said_aloud(brain: Brain, vault: Path) -> None:
    async with running(ScriptLLM(["x"]), brain=brain) as h:
        h.loop.say("note that my password is hunter two")
        await h.events.until_idle_after(1)
        (vault / "inbox").write_text("a file where the folder should be")
        h.loop.say("note that I need solder")
        await h.events.until_idle_after(2)
        assert [r.text for r in h.events.replies] == [
            "That sounds like a password or a key, so I didn't save it.",
            "Sorry, I couldn't save that note.",
        ]


NOTE = {b"p1": "note that the case needs", b"p2": "a USB port"}


async def test_continuing_a_cut_off_note_keeps_only_the_whole_one(
    brain: Brain, vault: Path
) -> None:
    sink = Sink(hold=True)
    async with running(
        ScriptLLM(["x"]), sink=sink, stt=ScriptSTT(NOTE), clock=Clock(), brain=brain
    ) as h:
        h.loop.submit(Wake())
        h.loop.submit(Utterance(audio=b"p1"))
        await sink.until_played(b"Noted.")
        assert inbox(vault) == ["The case needs"]
        h.loop.submit(Wake())
        h.loop.submit(Utterance(audio=b"p2"))
        await h.events.until(lambda: len(h.events.replies) >= 2)
    assert inbox(vault) == ["The case needs a USB port"]


async def test_a_press_while_the_note_is_being_written_loses_nothing(
    brain: Brain, vault: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    writing, go = threading.Event(), threading.Event()
    undo = Taken.undo
    undone: list[Path] = []
    monkeypatch.setattr(Taken, "undo", lambda self: (undone.append(self.path), undo(self))[1])
    write = brain._vault.refresh

    def slow() -> set[str]:
        writing.set()
        go.wait(5)
        return write()

    brain._vault.refresh = slow  # type: ignore[method-assign]
    async with running(ScriptLLM(["x"]), stt=ScriptSTT(NOTE), clock=Clock(), brain=brain) as h:
        h.loop.submit(Wake())
        h.loop.submit(Utterance(audio=b"p1"))
        assert await asyncio.to_thread(writing.wait, 2)
        h.loop.submit(Wake())
        h.loop.submit(Utterance(audio=b"p2"))
        await h.events.until(lambda: sum(isinstance(e, Transcript) for e in h.events.events) == 2)
        go.set()
        await h.events.until(lambda: len(h.events.replies) >= 1)
    assert len(undone) == 1
    assert inbox(vault) == ["The case needs a USB port"]
