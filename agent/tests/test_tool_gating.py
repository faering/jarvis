"""Which tools the LLM is offered: by resolved capability at startup (#74), and per turn by
what the moment allows (``available``, ``choices``)."""

import pytest
from pydantic import BaseModel

from jarvis_agent.backends import ToolCall
from jarvis_agent.screens import Screens
from jarvis_agent.tools import Tool, ToolContext, ToolRegistry
from jarvis_agent.tools.builtin import NoParams

pytestmark = pytest.mark.anyio


class Pick(BaseModel):
    screen: str


async def _ok(_: BaseModel, __: ToolContext) -> str:
    return "ok"


def _screens(context: ToolContext) -> dict[str, list[str]]:
    return {"screen": list(context.screens.available) if context.screens else []}


PLAIN = Tool("plain", "", NoParams, _ok)
SEEING = Tool("look", "", NoParams, _ok, requires=("vision",))
PICK = Tool(
    "pick",
    "",
    Pick,
    _ok,
    available=lambda c: c.screens is not None,
    choices=_screens,
)


def test_only_keeps_tools_whose_capabilities_are_enabled() -> None:
    registry = ToolRegistry.of([PLAIN, SEEING], timeout_s=1.5)
    assert registry.only({"notes"}).names == ["plain"]
    assert registry.only({"vision", "notes"}).names == ["look", "plain"]
    assert registry.only(set()).timeout_s == 1.5  # settings carry over


def test_specs_without_context_lists_every_tool() -> None:
    assert [s["function"]["name"] for s in ToolRegistry.of([PLAIN, PICK]).specs()] == [
        "plain",
        "pick",
    ]


def test_specs_offer_a_tool_only_when_available_with_its_choices() -> None:
    registry = ToolRegistry.of([PLAIN, PICK])
    assert [s["function"]["name"] for s in registry.specs(ToolContext())] == ["plain"]

    context = ToolContext(screens=Screens(("face", "orb"), "face"))
    pick = registry.specs(context)[1]["function"]["parameters"]
    assert pick["properties"]["screen"] == {"type": "string", "enum": ["face", "orb"]}
    # The tool's own schema is untouched.
    assert "enum" not in PICK.spec()["function"]["parameters"]["properties"]["screen"]


async def test_running_an_unavailable_tool_is_an_error_for_the_model() -> None:
    result = await ToolRegistry.of([PICK]).run(
        ToolCall("c1", "pick", '{"screen": "orb"}'), ToolContext()
    )
    assert (result.outcome, result.content) == (
        "unknown",
        "error: pick isn't available right now",
    )
