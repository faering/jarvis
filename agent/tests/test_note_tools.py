"""``search_notes`` and ``read_note`` (#349), and when the runtime offers them."""

from pathlib import Path

import pytest
from vaults import put

from jarvis_agent.backends import ToolCall
from jarvis_agent.brain import Brain
from jarvis_agent.config import load_config
from jarvis_agent.runtime import _tools
from jarvis_agent.tools import ToolContext, ToolRegistry
from jarvis_agent.tools.notes import note_tools
from jarvis_agent.tools.registry import MAX_RESULT_CHARS

pytestmark = pytest.mark.anyio


async def run(brain: Brain, name: str, arguments: str) -> str:
    registry = ToolRegistry.of(note_tools(brain))
    return (await registry.run(ToolCall("1", name, arguments), ToolContext())).content


async def test_search_then_read(brain: Brain) -> None:
    found = await run(brain, "search_notes", '{"query": "silence"}')
    assert "- tap-to-talk > Decisions (by mattias, 2026-12-13): " in found
    note = await run(brain, "read_note", '{"name": "[[tap-to-talk]]"}')
    assert "One press starts listening." in note and "## Decisions" in note
    part = await run(brain, "read_note", '{"name": "tap-to-talk", "section": "decisions"}')
    assert "Silence ends the turn" in part and "One press" not in part


async def test_no_match_and_no_note(brain: Brain) -> None:
    assert "No notes match" in await run(brain, "search_notes", '{"query": "giraffe"}')
    assert "no such note" in await run(brain, "read_note", '{"name": "../README"}')


async def test_a_long_note_is_cut_and_says_which_sections_it_has(brain: Brain, vault: Path) -> None:
    put(vault, "projects/long.md", "# Long\n\n" + "word " * 900 + "\n\n## Later\nthe end")
    text = await run(brain, "read_note", '{"name": "long"}')
    assert len(text) <= MAX_RESULT_CHARS
    assert text.endswith("[cut; ask for one section: Later]")


@pytest.mark.parametrize(
    ("heavy", "offered"), [({}, True), ({"JARVIS_HEAVY_LLM_BASE_URL": "https://x.com/v1"}, False)]
)
def test_the_runtime_offers_note_tools_only_to_local_models(
    brain: Brain, heavy: dict[str, str], offered: bool
) -> None:
    if heavy:
        heavy |= {"JARVIS_HEAVY_LLM_BACKEND": "openai", "JARVIS_HEAVY_LLM_MODEL": "m"}
    config = load_config({"JARVIS_TOOLS": "on"} | heavy)
    registry = _tools(config, None, brain)
    assert registry is not None and "current_time" in registry.names
    assert ("search_notes" in registry.names) is offered
    assert ("read_note" in registry.names) is offered
