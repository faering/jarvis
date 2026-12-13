"""App commands: what the agent may ask the app to do (ADR 0013).

The agent decides and the app executes; the names are the schema's closed list
(``$defs.command``), and the app ignores any it doesn't know.

INITIAL APPROACH, to revisit (#223): a request is recognised by fixed phrases, matched on
the whole utterance before the model runs. Ideally the model decides through tool calling,
but the on-device model (1.5B on the CPU; the Hailo NPU isn't in use yet) can't be trusted
with that. Only the wordings below work, in English. With tool calling on (#128, ADR 0019)
the model can also send them (the ``minimize_window`` and ``show_presence`` tools); these
phrases stay the fast path, matched first.

``presence.show`` takes a screen id (#144): "show the orb" matches only ids the connected
app announced (``jarvis_agent.screens``), never a hardcoded list.
"""

import re
from dataclasses import dataclass
from enum import StrEnum

from jarvis_agent.screens import Screens


class AppCommand(StrEnum):
    WINDOW_MINIMIZE = "window.minimize"
    PRESENCE_SHOW = "presence.show"


@dataclass(frozen=True)
class CommandRequest:
    """A command the user asked for, with its argument (``screen`` for ``presence.show``)."""

    command: AppCommand
    screen: str | None = None

    @property
    def reply(self) -> str:
        if self.command is AppCommand.PRESENCE_SHOW:
            return f"Showing the {self.screen}."
        return REPLIES[self.command]


# The whole utterance, after normalize(), must be one of these.
PHRASES: dict[AppCommand, frozenset[str]] = {
    AppCommand.WINDOW_MINIMIZE: frozenset(
        {
            "minimize",
            "minimise",
            "minimize yourself",
            "minimise yourself",
            "minimize the window",
            "minimise the window",
            "minimize the app",
            "minimise the app",
            "hide",
            "hide yourself",
            "show me the desktop",
            "show the desktop",
            "go to the desktop",
        }
    ),
}

# What Jarvis says (and shows) when it runs the command.
REPLIES: dict[AppCommand, str] = {AppCommand.WINDOW_MINIMIZE: "Minimizing."}

# Politeness around a command: "Jarvis, could you minimize, please?"
_LEADING = ("hey", "ok", "okay", "jarvis", "please", "can", "could", "would", "will", "you")
_TRAILING = ("please", "now", "jarvis", "thanks", "thank you")


def normalize(text: str) -> str:
    """Lowercase words only, without the politeness around them."""
    words = re.sub(r"[^a-z]+", " ", text.lower()).split()
    while words and words[0] in _LEADING:
        words.pop(0)
    changed = True
    while changed:
        changed = False
        for tail in _TRAILING:
            n = len(tail.split())
            if len(words) > n and words[-n:] == tail.split():
                del words[-n:]
                changed = True
    return " ".join(words)


def match(text: str) -> AppCommand | None:
    """The command ``text`` asks for, if it is one of the fixed phrases."""
    phrase = normalize(text)
    for command, phrases in PHRASES.items():
        if phrase in phrases:
            return command
    return None


# "show the orb", "switch to the face screen", "go back to ambient": a verb, then a screen id.
_SHOW_SCREEN = re.compile(
    r"^(?:show(?: me)?|display|switch(?: back)? to|change to|go(?: back)? to|put on)"
    r"(?: the| your)? ([a-z0-9_-]+)(?: screen| view)?$"
)


def request(text: str, screens: Screens | None = None) -> CommandRequest | None:
    """The command ``text`` asks for, with its argument: a fixed phrase, or showing one of
    the ``screens`` the app announced."""
    if (command := match(text)) is not None:
        return CommandRequest(command)
    found = _SHOW_SCREEN.match(normalize(text))
    if found is not None and screens is not None and found[1] in screens.available:
        return CommandRequest(AppCommand.PRESENCE_SHOW, found[1])
    return None
