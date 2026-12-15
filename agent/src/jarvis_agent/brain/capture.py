"""Saving a note by phrase: "note that ..." goes to the vault's ``inbox/`` (#351).

Like the app commands (ADR 0013), the phrase is matched before the model runs, so it works
with any model and nothing is lost to a wrong tool choice. One new file per capture, never a
change to an existing one, so it can't collide with edits made elsewhere.
"""

import os
import re
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from jarvis_agent.logs import scrub

MAX_CHARS = 4_000
_POLITE = r"(?:(?:hey|ok|okay|jarvis|please|can|could|would|will|you)\b[\s,.!]*)*"
_NOTE = re.compile(
    rf"^\s*{_POLITE}(?:"
    r"(?:note|note down|write down|(?P<remember>remember)) that\b"
    r"|note(?: down)?\s*:"
    r"|(?:make|take) a note(?: that\b| of\b|\s*[:,.]))"
    r"[\s,:.]*(?P<text>\w.*)$",
    re.IGNORECASE | re.DOTALL,
)
# Credentials never go in the vault (its SCHEMA.md). Best effort: spoken text has no format.
_SECRETS = re.compile(
    r"\b(?:password|passcode|passphrase|api key|access token|secret key|private key"
    r"|recovery codes?|card number|cvv)\b[^.]{0,40}?(?:\b(?:is|are)\b|[:=])"
    r"|\bpin(?: code| number)?\b[^.]{0,40}?\bis \d(?:[ -]?\d){3,}"
    r"|\b\d(?:[ -]?\d){12,18}\b",
    re.IGNORECASE,
)
# The vault bans these characters (its pre-commit hook).
_PLAIN = str.maketrans({"\N{EN DASH}": "-", "\N{EM DASH}": "-", "\N{MIDDLE DOT}": ","})


class LooksSecret(ValueError):
    """The text looks like a credential, so it was not saved."""


@dataclass(frozen=True)
class Taken:
    """A saved note, so that it can be taken back (a continued turn says it again)."""

    path: Path

    def undo(self) -> None:
        self.path.unlink(missing_ok=True)


def note_request(text: str) -> str | None:
    """What "note that ..." asks to save, or None if ``text`` isn't such a request."""
    match = _NOTE.match(text)
    if match is None:
        return None
    note = " ".join(match["text"].translate(_PLAIN).split())
    if note.endswith("?"):
        if match["remember"]:  # "remember that film we saw?" asks, it doesn't tell
            return None
        note = note.rstrip("? ") + "."  # "could you note that ...?"
    return note[0].upper() + note[1:]


def write_note(
    inbox: Path, text: str, *, now: datetime, voice: str, ids: Collection[str], turn: str
) -> Taken:
    """Write ``text`` as a new inbox note. Blocking. Raises ``LooksSecret`` or ``OSError``."""
    if _SECRETS.search(text) or scrub(text) != text:
        raise LooksSecret
    text = text[:MAX_CHARS]
    content = (
        f"---\nid: {_free_id(f'{now:%Y%m%d-%H%M}', ids)}\nvoice: {voice}\n"
        f"created: {now:%Y-%m-%d}\nderived_from: []\ntags: [inbox]\nsensitivity: private\n---\n"
        f"# {_title(text)}\n\n{text}\n\n"
        f"Told to Jarvis on {now:%Y-%m-%d} at {now:%H:%M} (turn {turn}).\n"
    )
    inbox.mkdir(exist_ok=True)
    name = f"{now:%Y-%m-%d-%H%M%S}-{_slug(text)}"
    for n in range(1, 100):
        path = inbox / (f"{name}.md" if n == 1 else f"{name}-{n}.md")
        try:
            file = path.open("x", encoding="utf-8")
        except FileExistsError:
            continue
        try:
            with file:
                file.write(content)
                file.flush()
                os.fsync(file.fileno())  # a handheld can lose power at any moment
        except OSError:
            path.unlink(missing_ok=True)
            raise
        return Taken(path)
    raise FileExistsError(name)


def _free_id(base: str, ids: Collection[str]) -> str:
    n, candidate = 1, base
    while candidate in ids:
        n += 1
        candidate = f"{base}-{n}"
    return candidate


def _title(text: str) -> str:
    words = text.lstrip("# ").split()
    title = " ".join(words[:8])[:80].rstrip(".,;:!")
    return title or "Note"


def _slug(text: str) -> str:
    words = re.findall(r"[a-z0-9]+", text.lower())[:6]
    return "-".join(words)[:50].strip("-") or "note"
