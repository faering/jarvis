"""Keyword search over the vault: SQLite FTS5 in memory, one row per section (#349).

Rebuilt at startup and kept current per changed note, so there is nothing to back up or
migrate. Ranked by BM25, titles and headings above body text. The vector half of hybrid
search joins here once the store is chosen (#347, ADR 0020).
"""

import re
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from jarvis_agent.brain.vault import Note

MAX_TERMS = 12
# Words a spoken question is full of and that say nothing about its topic.
STOP = frozenset(
    "a about an and any are at be can could did do does for from had has have how i in is it "
    "jarvis me my of on or our please said say search tell that the this to was we were what "
    "when where which who why will with would you your find note notes".split()
)


@dataclass(frozen=True)
class Hit:
    note: Note
    heading: str
    snippet: str


class KeywordIndex:
    def __init__(self) -> None:
        # Used from worker threads, one at a time: ``Brain`` holds a lock.
        self._db = sqlite3.connect(":memory:", check_same_thread=False)
        self._db.execute(
            "CREATE VIRTUAL TABLE sections USING fts5("
            "path UNINDEXED, title, heading, body, joined, tokenize = 'porter unicode61')"
        )

    def update(self, changed: Iterable[str], notes: Mapping[str, Note]) -> None:
        with self._db:
            for path in changed:
                self._db.execute("DELETE FROM sections WHERE path = ?", (path,))
                note = notes.get(path)
                if note is None or note.secret:
                    continue
                name = note.name.replace("-", " ")
                title = note.title if name.lower() == note.title.lower() else f"{note.title} {name}"
                sections = [(s.heading, s.text) for s in note.sections] or [("", "")]
                self._db.executemany(
                    "INSERT INTO sections VALUES (?, ?, ?, ?, ?)",
                    [
                        (path, title, heading, text, _joined(f"{title} {heading} {text}"))
                        for heading, text in sections
                    ],
                )

    def search(self, query: str, notes: Mapping[str, Note], limit: int) -> list[Hit]:
        """The best section of each of the best notes."""
        match = _match(query)
        if not match:
            return []
        rows = self._db.execute(
            "SELECT path, heading, snippet(sections, 3, '', '', '...', 24) FROM sections "
            "WHERE sections MATCH ? ORDER BY bm25(sections, 0, 4, 2, 1, 1)",
            (match,),
        )
        hits: dict[str, Hit] = {}
        for path, heading, snippet in rows:
            if path not in hits:
                hits[path] = Hit(notes[path], heading, " ".join(snippet.split()))
                if len(hits) == limit:
                    break
        return list(hits.values())

    def close(self) -> None:
        self._db.close()


def _joined(text: str) -> str:
    """Hyphenated words as one, so "wifi" finds "Wi-Fi"."""
    return " ".join(w.replace("-", "") for w in re.findall(r"\w+(?:-\w+)+", text))


def _match(query: str) -> str:
    """Any of the query's words, quoted so FTS5 reads none of them as an operator."""
    words = list(dict.fromkeys(re.findall(r"\w+", query.lower())))
    terms = [w for w in words if w not in STOP] or words
    return " OR ".join(f'"{term}"' for term in terms[:MAX_TERMS])
