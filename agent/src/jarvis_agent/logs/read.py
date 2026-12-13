"""Read the log folder the way ``jarvis-logs`` does (docs/logging.md, "Reading logs").

The parser is the one in ``scripts/logs/jarvis-logs`` (a test runs both over
``docs/logging-examples.log``, so they can't drift); the script itself isn't in the image.
Read-only and bounded, for the ``read_logs`` tool (#127):

- Only regular ``jarvis-<component>-YYYY-MM-DD.log`` files directly in the folder, opened
  read-only with ``O_NOFOLLOW``: a symlink or anything else is skipped.
- At most ``max_bytes`` per call, read from the end of the newest files, so a 500 MiB day
  file costs the same as a small one. ``ReadResult.partial`` says when older lines were left.

Blocking file I/O: call it off the event loop (``asyncio.to_thread``).
"""

import os
import re
import stat
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from jarvis_agent.logs.watch import FILE_RE

LEVELS = ("TRACE", "DEBUG", "INFO", "WARN", "ERROR", "FATAL")
MAX_BYTES = 4 * 1024 * 1024  # a few ms to read and parse on the Pi

LINE_RE = re.compile(
    r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3}Z)\] "
    r"\[(TRACE|DEBUG|INFO |WARN |ERROR|FATAL)\] "
    r"\[([^\]]*)\] \[([^\]]*)\] \[([0-9a-f]{8}|-{8})\] ?(.*)$"
)
_VALUE = r'(?:"(?:[^"\\]|\\.)*"|[^\s"]*)'
ATTR_RE = re.compile(r'([^\s="]+)=(' + _VALUE + r")")
ATTRS_RE = re.compile(r'^[^\s="]+=' + _VALUE + r'(?: [^\s="]+=' + _VALUE + r")*$")
UNESCAPE = {"n": "\n", "r": "\r", "t": "\t", '"': '"', "\\": "\\"}


@dataclass
class Record:
    """One record; ``ts`` sorts as text, ``""`` and ``level`` None for an orphan line."""

    ts: str
    level: str | None
    component: str
    logger: str
    turn: str
    message: str
    attrs: dict[str, str] = field(default_factory=dict)
    lines: list[str] = field(default_factory=list)  # raw, continuation lines included

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


def _unescape(s: str) -> str:
    return re.sub(r"\\(.)", lambda m: UNESCAPE.get(m.group(1), "\\" + m.group(1)), s)


def split_body(body: str) -> tuple[str, dict[str, str]]:
    """Split ``<message>  k=v k="v v"`` into the message and its attributes."""
    i = body.find("  ")
    while i != -1:
        tail = body[i + 2 :]
        if ATTRS_RE.match(tail):
            attrs = {}
            for k, v in ATTR_RE.findall(tail):
                attrs[k] = _unescape(v[1:-1]) if v.startswith('"') else v
            return body[:i], attrs
        i = body.find("  ", i + 1)
    return body, {}


def parse_line(line: str) -> Record | None:
    m = LINE_RE.match(line)
    if not m:
        return None
    ts, level, comp, logger, turn, body = m.groups()
    msg, attrs = split_body(body)
    return Record(ts, level.strip(), comp, logger, turn, msg.replace("\\n", "\n"), attrs, [line])


def parse(lines: Iterable[str]) -> Iterator[Record]:
    """Records from lines; a line that doesn't start a record belongs to the one above."""
    cur: Record | None = None
    for raw in lines:
        line = raw.rstrip("\n")
        rec = parse_line(line) if line.startswith("[") else None
        if rec is None and cur is not None:
            cur.lines.append(line)
            continue
        if cur is not None:
            yield cur
        cur = rec or Record("", None, "", "", "", line, lines=[line])
    if cur is not None:
        yield cur


def fmt_ts(t: datetime) -> str:
    """``2026-09-27 15:44:38.101Z``, as in the line (compares with ``Record.ts`` as text)."""
    t = t.astimezone(UTC)
    return t.strftime("%Y-%m-%d %H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


@dataclass(frozen=True)
class LogFile:
    path: Path
    component: str
    day: date
    size: int


def log_files(folder: Path) -> list[LogFile]:
    """Regular files named ``jarvis-<component>-YYYY-MM-DD.log``; anything else is ignored."""
    out = []
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return []
    for entry in entries:
        m = FILE_RE.match(entry.name)
        if not m:
            continue
        try:
            day = date.fromisoformat(m.group(2))
            st = entry.stat(follow_symlinks=False)
        except ValueError, OSError:
            continue
        if stat.S_ISREG(st.st_mode):
            out.append(LogFile(Path(entry.path), m.group(1), day, st.st_size))
    return sorted(out, key=lambda f: (f.day, f.component))


def tail(f: LogFile, max_bytes: int) -> list[str]:
    """The file's last ``max_bytes`` (up to its listed size) as whole lines. Never follows a
    symlink, never writes; an unreadable file reads as empty."""
    start = max(0, f.size - max_bytes)
    try:
        fd = os.open(f.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return []
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return []
        data = os.pread(fd, f.size - start, start)
    except OSError:
        return []
    finally:
        os.close(fd)
    lines = data.decode("utf-8", errors="replace").splitlines()
    return lines[1:] if start > 0 and lines else lines  # the first one is cut


@dataclass(frozen=True)
class Query:
    """``since``: like ``Record.ts``. ``min_level``: records below it are dropped, TRACE
    included unless asked for. ``contains``: case-insensitive, on the record's text."""

    since: str
    components: frozenset[str] | None = None
    min_level: str = "DEBUG"
    turn: str | None = None
    contains: str | None = None

    def file_ok(self, f: LogFile) -> bool:
        if self.components and f.component not in self.components:
            return False
        return f.day.isoformat() >= self.since[:10]

    def __call__(self, r: Record) -> bool:
        if r.level is None or LEVELS.index(r.level) < LEVELS.index(self.min_level):
            return False
        if self.components and r.component not in self.components:
            return False
        if self.turn and r.turn != self.turn:
            return False
        if self.contains and self.contains.lower() not in r.text.lower():
            return False
        return r.ts >= self.since


@dataclass(frozen=True)
class ReadResult:
    records: list[Record]  # oldest first
    partial: bool  # older lines in the window were not read (the byte budget ran out)


def read(folder: Path, query: Query, max_bytes: int = MAX_BYTES) -> ReadResult:
    """The matching records, newest days first until ``max_bytes`` is spent."""
    by_day: dict[date, list[LogFile]] = {}
    for f in log_files(folder):
        if query.file_ok(f):
            by_day.setdefault(f.day, []).append(f)
    left, partial = max_bytes, False
    records: list[Record] = []
    for day in sorted(by_day, reverse=True):
        files = by_day[day]
        if left <= 0:
            partial = True
            break
        share = left // len(files)
        for f in files:
            take = min(f.size, share)
            left -= take
            parsed = list(parse(tail(f, take)))
            first = next((r.ts for r in parsed if r.ts), "")
            if take < f.size and (not first or first >= query.since):
                partial = True  # the part not read may still be in the window
            records.extend(r for r in parsed if query(r))
    records.sort(key=lambda r: r.ts)
    return ReadResult(records, partial)
