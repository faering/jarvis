"""The vault's files: which notes there are, and what their frontmatter says.

``Vault.refresh()`` re-reads only files that changed (by mtime and size), so calling it
before every search is cheap. All calls block: run them in a thread.
"""

import logging
import re
from dataclasses import dataclass
from pathlib import Path

from jarvis_agent.logs import kv

log = logging.getLogger(__name__)

SKIP = frozenset({"templates", "generated", "scripts"})  # top folders without notes
MAX_BYTES = 1_000_000  # a note, not a dump
SENSITIVITY = ("open", "private", "secret")
_FIELD = re.compile(r"^([a-z_]+):[ \t]*(.*)$")
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")
_FENCE = re.compile(r"^\s*(```|~~~)")


@dataclass(frozen=True)
class Section:
    heading: str  # "" = the text before the first subheading
    text: str


@dataclass(frozen=True)
class Note:
    path: str  # relative to the vault, with "/"
    title: str
    fields: dict[str, str]
    sections: tuple[Section, ...]

    @property
    def name(self) -> str:
        """What a ``[[wikilink]]`` calls it."""
        return self.path.rsplit("/", 1)[-1].removesuffix(".md")

    @property
    def secret(self) -> bool:
        return self.fields["sensitivity"] == "secret"


class Vault:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.notes: dict[str, Note] = {}  # path -> note, secret ones without their text
        self._seen: dict[str, tuple[int, int]] = {}

    def refresh(self) -> set[str]:
        """Re-read what changed on disk; returns the paths that changed or are gone."""
        found: dict[str, tuple[int, int]] = {}
        changed: set[str] = set()
        for file in self._files():
            path = file.relative_to(self.root).as_posix()
            try:
                stat = file.stat()
                stamp = (stat.st_mtime_ns, stat.st_size)
                if self._seen.get(path) != stamp:
                    if stat.st_size > MAX_BYTES:
                        raise ValueError("too large")
                    self.notes[path] = parse(path, file.read_text(encoding="utf-8"))
                    changed.add(path)
            except (OSError, ValueError) as exc:  # gone meanwhile, not UTF-8, too large
                log.warning("note skipped", extra=kv(reason=type(exc).__name__))
                continue
            found[path] = stamp
        for path in self.notes.keys() - found.keys():
            del self.notes[path]
            changed.add(path)
        self._seen = found
        return changed

    def _files(self) -> list[Path]:
        """Notes are in folders; top-level files and folder READMEs are about the vault.
        Hidden folders (.git, .obsidian) and links that could lead outside are skipped."""
        files: list[Path] = []
        for folder, dirs, names in self.root.walk():
            top = folder == self.root
            dirs[:] = sorted(
                d
                for d in dirs
                if not d.startswith(".")
                and not (top and d in SKIP)
                and not (folder / d).is_symlink()
            )
            if not top:
                files += [
                    folder / n
                    for n in sorted(names)
                    if n.endswith(".md")
                    and n != "README.md"
                    and not n.startswith(".")
                    and not (folder / n).is_symlink()
                ]
        return files


def parse(path: str, text: str) -> Note:
    """A note from its text. Its sensitivity fails closed: a value that isn't one of the
    three levels, or frontmatter that never ends, counts as secret; none means private."""
    lines = text.removeprefix("﻿").splitlines()
    fields: dict[str, str] = {}
    levels: list[str] = []
    body = lines
    if lines and lines[0].strip() == "---":
        end = next((i for i, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
        if end is None:
            levels.append("secret")
        for line in lines[1:end]:
            if match := _FIELD.match(line):
                value = match[2].split(" #", 1)[0].strip().strip("\"'")
                fields[match[1]] = value
                if match[1] == "sensitivity":
                    levels.append(value.lower())
        body = lines[end + 1 :] if end is not None else []
    if any(level not in SENSITIVITY or level == "secret" for level in levels):
        fields["sensitivity"] = "secret"
        return Note(path, "", fields, ())
    fields["sensitivity"] = levels[-1] if levels else "private"
    title, sections = _split(body)
    return Note(path, title or path.rsplit("/", 1)[-1].removesuffix(".md"), fields, sections)


def _split(lines: list[str]) -> tuple[str, tuple[Section, ...]]:
    """The title (the first ``#`` heading) and the text per heading."""
    title = ""
    sections: list[Section] = []
    heading, text, fenced = "", [], False

    def close() -> None:
        content = "\n".join(text).strip()
        if content:
            sections.append(Section(heading, content))

    for line in lines:
        if _FENCE.match(line):
            fenced = not fenced
        match = None if fenced else _HEADING.match(line)
        if match is None:
            text.append(line)
            continue
        close()
        text = []
        if len(match[1]) == 1 and not title:
            title, heading = match[2], ""
        else:
            heading = match[2]
    close()
    return title, tuple(sections)
