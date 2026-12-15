"""``Brain``: the vault, its index and captures behind one async interface."""

import asyncio
import logging
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from jarvis_agent.brain.capture import Taken, write_note
from jarvis_agent.brain.config import BrainSettings
from jarvis_agent.brain.search import Hit, KeywordIndex
from jarvis_agent.brain.vault import Note, Vault
from jarvis_agent.logs import kv

log = logging.getLogger(__name__)


class Brain:
    """File and index work runs in a thread, one call at a time."""

    def __init__(
        self,
        root: Path,
        *,
        voice: str = "mattias",
        now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
    ) -> None:
        self._vault = Vault(root)
        self._index = KeywordIndex()
        self._voice = voice
        self._now = now
        self._lock = threading.Lock()

    async def refresh(self) -> int:
        """Pick up changes on disk; returns how many notes can be searched."""
        return await asyncio.to_thread(self._locked, self._readable)

    async def search(self, query: str, limit: int = 5) -> list[Hit]:
        return await asyncio.to_thread(
            self._locked, lambda: self._index.search(query, self._vault.notes, limit)
        )

    async def read(self, name: str) -> Note | None:
        """The note called ``name`` (as in ``[[name]]``) or at that path, if it may be read."""
        return await asyncio.to_thread(self._locked, lambda: self._find(name))

    async def take_note(self, text: str, *, turn: str = "-") -> Taken:
        """Save ``text`` to ``inbox/``. Raises ``LooksSecret`` or ``OSError``."""

        def write() -> Taken:
            return write_note(
                self._vault.root / "inbox",
                text,
                now=self._now(),
                voice=self._voice,
                ids={n.fields.get("id", "") for n in self._vault.notes.values()},
                turn=turn,
            )

        taken = await asyncio.to_thread(self._locked, write)
        log.info("note saved", extra=kv(chars=len(text)))  # never its words, or its file name
        return taken

    def close(self) -> None:
        with self._lock:
            self._index.close()

    def _locked[T](self, work: Callable[[], T]) -> T:
        with self._lock:
            if changed := self._vault.refresh():
                self._index.update(changed, self._vault.notes)
            return work()

    def _readable(self) -> int:
        return sum(1 for note in self._vault.notes.values() if not note.secret)

    def _find(self, name: str) -> Note | None:
        wanted = name.strip().strip("[]").split("|")[0].split("#")[0].strip().lower()
        wanted = wanted.removesuffix(".md")
        for note in self._vault.notes.values():
            if not note.secret and wanted in (
                note.name.lower(),
                note.path.lower().removesuffix(".md"),
            ):
                return note
        return None


async def open_brain(settings: BrainSettings) -> Brain | None:
    """The brain at ``[brain] dir``. A missing folder is logged, not fatal: Jarvis works
    without his notes."""
    if not settings.dir:
        return None
    root = Path(settings.dir)
    if not root.is_dir():
        log.error("no brain: the folder doesn't exist", extra=kv(dir=str(root)))
        return None
    brain = Brain(root, voice=settings.voice)
    log.info("brain opened", extra=kv(dir=str(root), notes=await brain.refresh()))
    return brain
