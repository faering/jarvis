"""The log budget watcher (docs/logging.md, "Files and budget"); protects the SD card.

Every ``interval_s`` it measures the log folder against its budget and each component's
file for today (UTC) against the daily cap. At ``alert_pct`` of either it logs one WARN and
tells its subscribers (the WebSocket clients); once its usage has dropped below
``clear_pct`` it tells them the alert is over (``active=False``), and that budget can alert
again. The folder is read in a worker thread, so the event loop (and the voice loop on it)
never waits on the disk.
"""

import asyncio
import contextlib
import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from jarvis_agent.logs.config import LogSettings
from jarvis_agent.logs.files import MIB
from jarvis_agent.logs.format import kv

log = logging.getLogger(__name__)

GIB = 1024 * MIB
FOLDER = "folder"  # the scope of the folder budget; other scopes are component names
# The files `jarvis-logs` counts and prunes: jarvis-<component>-YYYY-MM-DD.log
FILE_RE = re.compile(r"^jarvis-([a-z0-9][a-z0-9_.-]*)-(\d{4}-\d{2}-\d{2})\.log$")


@dataclass(frozen=True)
class Usage:
    """Bytes used of a budget: the folder's, or one component's daily cap."""

    scope: str
    used: int
    budget: int

    @property
    def pct(self) -> float:
        return 100 * self.used / self.budget


@dataclass(frozen=True)
class Alert:
    """What Jarvis tells the user; ``code``, ``message`` and ``active`` go to the app as-is.
    ``active=False`` ends the alert with the same code and message (the app drops its banner)."""

    code: str
    message: str
    scope: str
    active: bool = True


type Listener = Callable[[Alert], None]


def measure(directory: Path, today: str, budget: int, daily_cap: int) -> list[Usage]:
    """The folder total, then each component's file for ``today``. Blocking: run it in a
    thread. A file that disappears while it is read (pruned) counts as empty."""
    total = 0
    daily: dict[str, int] = {}
    with os.scandir(directory) as entries:
        for entry in entries:
            match = FILE_RE.match(entry.name)
            if match is None:
                continue
            try:
                size = entry.stat(follow_symlinks=False).st_size
            except FileNotFoundError:
                continue
            total += size
            component, day = match.groups()
            if day == today:
                daily[component] = daily.get(component, 0) + size
    usage = [Usage(FOLDER, total, budget)]
    return usage + [Usage(c, size, daily_cap) for c, size in sorted(daily.items())]


def _alert(usage: Usage) -> Alert:
    pct = int(usage.pct)
    if usage.scope == FOLDER:
        message = f"Logs are at {pct}% of their {usage.budget // GIB} GiB budget."
    else:
        cap = usage.budget // MIB
        message = f"Today's {usage.scope} log is at {pct}% of its {cap} MiB daily cap."
    return Alert("log_budget", message, usage.scope)


class LogBudgetWatcher:
    def __init__(
        self,
        directory: Path,
        *,
        budget: int,
        daily_cap: int,
        alert_pct: float = 80,
        clear_pct: float = 70,
        interval_s: float = 60,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.directory = Path(directory)
        self.budget = budget
        self.daily_cap = daily_cap
        self.alert_pct = alert_pct
        self.clear_pct = clear_pct
        self.interval_s = interval_s
        self._clock = clock
        self._active: dict[str, Alert] = {}  # scope -> its alert, until below clear_pct
        self._listeners: list[Listener] = []
        self._failing = False  # the "cannot read" WARN was logged
        self._task: asyncio.Task[None] | None = None

    @classmethod
    def from_settings(cls, settings: LogSettings) -> LogBudgetWatcher | None:
        """None when there is no log folder (stderr only)."""
        if settings.dir is None:
            return None
        return cls(
            Path(settings.dir),
            budget=settings.budget_gb * GIB,
            daily_cap=settings.daily_cap_mb * MIB,
            alert_pct=settings.alert_pct,
            clear_pct=settings.clear_pct,
            interval_s=settings.watch_interval_s,
        )

    @property
    def active(self) -> list[Alert]:
        """Alerts still above ``clear_pct``: a client that connects later gets these."""
        return list(self._active.values())

    def subscribe(self, listener: Listener) -> Callable[[], None]:
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    async def check(self) -> list[Alert]:
        """One measurement; returns (and publishes) what changed: the alerts it raised, and
        the ones that ended, with ``active=False``."""
        today = self._clock().astimezone(UTC).strftime("%Y-%m-%d")
        try:
            usages = await asyncio.to_thread(
                measure, self.directory, today, self.budget, self.daily_cap
            )
        except OSError as exc:
            if not self._failing:
                self._failing = True
                log.warning(
                    "cannot read the log folder",
                    extra=kv(dir=str(self.directory), **{"error.type": type(exc).__name__}),
                )
            return []
        self._failing = False
        seen = {u.scope for u in usages}
        changed = [  # a component with no file today is at 0%
            self._clear(scope) for scope in [s for s in self._active if s not in seen]
        ]
        for usage in usages:
            if usage.scope in self._active:
                if usage.pct < self.clear_pct:
                    changed.append(self._clear(usage.scope))
            elif usage.pct >= self.alert_pct:
                alert = _alert(usage)
                self._active[usage.scope] = alert
                changed.append(alert)
                log.warning(
                    "log budget at %d%%",
                    int(self.alert_pct),
                    extra=kv(
                        scope=usage.scope,
                        used_mb=usage.used // MIB,
                        budget_mb=usage.budget // MIB,
                        pct=round(usage.pct, 1),
                    ),
                )
        for alert in changed:
            for listener in list(self._listeners):
                listener(alert)
        return changed

    def _clear(self, scope: str) -> Alert:
        log.info("log budget below %d%%", int(self.clear_pct), extra=kv(scope=scope))
        return replace(self._active.pop(scope), active=False)

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="log-budget-watcher")

    async def aclose(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None

    async def _run(self) -> None:
        while True:
            try:
                await self.check()
            except Exception:
                log.exception("log budget check failed")
            await asyncio.sleep(self.interval_s)
