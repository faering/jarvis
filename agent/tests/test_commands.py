"""Fixed-phrase app commands (ADR 0013; an initial approach until the model decides, #223)."""

import json
from pathlib import Path

import pytest

from jarvis_agent.commands import PHRASES, REPLIES, AppCommand, CommandRequest, match, request
from jarvis_agent.screens import Screens

SCHEMA_PATH = Path(__file__).resolve().parents[2] / "packages/protocol/protocol.schema.json"


def test_commands_are_the_schemas_closed_list() -> None:
    schema = json.loads(SCHEMA_PATH.read_text())
    names = schema["$defs"]["command"]["properties"]["name"]["enum"]
    assert {c.value for c in AppCommand} == set(names)
    # presence.show has no fixed list: its phrase names a screen the app announced (#144).
    assert PHRASES.keys() == REPLIES.keys() == set(AppCommand) - {AppCommand.PRESENCE_SHOW}


@pytest.mark.parametrize(
    "text",
    [
        "minimize",
        "Minimize.",
        "MINIMISE!",
        "Minimize yourself",
        "Jarvis, minimize.",
        "Hey Jarvis, could you minimize, please?",
        "Can you hide?",
        "hide yourself now",
        "Show me the desktop",
        "go to the desktop, thanks",
        "  minimize the window  ",
    ],
)
def test_minimize_phrases(text: str) -> None:
    assert match(text) is AppCommand.WINDOW_MINIMIZE


@pytest.mark.parametrize(
    "text",
    [
        "",
        "how do I minimize risk in my 3D prints?",
        "minimize the number of meetings tomorrow",
        "don't minimize",
        "where can I hide the cables",
        "what's on the desktop",
        "please",
        "Jarvis",
    ],
)
def test_other_utterances_are_not_commands(text: str) -> None:
    assert match(text) is None


# ---- presence.show (#144) -----------------------------------------------------------------

SCREENS = Screens(("face", "orb", "ambient"), "face")


@pytest.mark.parametrize(
    ("text", "screen"),
    [
        ("show the orb", "orb"),
        ("Jarvis, show me the face, please.", "face"),
        ("Switch to the ambient screen", "ambient"),
        ("switch back to the face", "face"),
        ("go back to orb", "orb"),
        ("Could you display your orb?", "orb"),
        ("change to the ambient view", "ambient"),
    ],
)
def test_show_a_screen_the_app_announced(text: str, screen: str) -> None:
    found = request(text, SCREENS)
    assert found == CommandRequest(AppCommand.PRESENCE_SHOW, screen)
    assert found.reply == f"Showing the {screen}."


@pytest.mark.parametrize(
    "text",
    [
        "show the hologram",  # not in the app's catalogue
        "show me the weather",
        "show the orb to my friend",
        "what does the orb do",
    ],
)
def test_other_show_phrases_are_not_commands(text: str) -> None:
    assert request(text, SCREENS) is None


def test_no_screen_phrases_before_the_app_announced_any() -> None:
    assert request("show the orb", None) is None
    assert request("show the orb", Screens(())) is None


def test_fixed_phrases_come_first() -> None:
    desktop = Screens(("desktop",))  # an odd catalogue must not shadow minimize
    assert request("show the desktop", desktop) == CommandRequest(AppCommand.WINDOW_MINIMIZE)
    minimize = request("minimize", None)
    assert minimize is not None and minimize.reply == "Minimizing."
