"""``read_logs`` (#127): Jarvis reads its own log folder, read-only, bounded and redacted."""

import importlib.machinery
import importlib.util
import sys
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from jarvis_agent import logs
from jarvis_agent.backends import ToolCall
from jarvis_agent.logs import LogSettings
from jarvis_agent.logs.read import Query, log_files, parse, read
from jarvis_agent.tools import ToolContext, ToolRegistry, builtin_tools
from jarvis_agent.tools.logs import READ_LOGS, ReadLogsParams, log_dir, read_logs, summarize
from jarvis_agent.tools.registry import MAX_RESULT_CHARS

REPO = Path(__file__).parents[2]
FIXTURE = REPO / "docs" / "logging-examples.log"
SCRIPT = REPO / "scripts" / "logs" / "jarvis-logs"
NOW = datetime(2026, 9, 27, 16, 30, tzinfo=UTC)
DAY = "2026-09-27"

pytestmark = pytest.mark.anyio


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    """The shared fixture split into one file per component, as the writers would."""
    by_component: dict[str, list[str]] = {}
    for record in parse(FIXTURE.read_text().splitlines()):
        by_component.setdefault(record.component, []).extend(record.lines)
    for component, lines in by_component.items():
        (tmp_path / f"jarvis-{component}-{DAY}.log").write_text("\n".join(lines) + "\n")
    return tmp_path


@pytest.fixture(autouse=True)
def _no_leftover_logging() -> Iterator[None]:
    yield
    logs.shutdown()


def params(**kwargs: object) -> ReadLogsParams:
    return ReadLogsParams.model_validate(kwargs)


# ---- the reader ------------------------------------------------------------------------


@pytest.mark.skipif(not SCRIPT.exists(), reason="needs the repo's scripts/")
def test_the_parser_matches_jarvis_logs_on_the_shared_fixture() -> None:
    loader = importlib.machinery.SourceFileLoader("jarvis_logs", str(SCRIPT))
    spec = importlib.util.spec_from_loader("jarvis_logs", loader)
    assert spec is not None
    script = importlib.util.module_from_spec(spec)
    sys.modules["jarvis_logs"] = script  # its dataclasses look their module up
    loader.exec_module(script)
    lines = FIXTURE.read_text().splitlines()
    ours = [vars(r) for r in parse(lines)]
    theirs = [vars(r) for r in script.parse(lines)]
    assert ours == theirs and len(ours) > 5


def test_only_regular_log_files_in_the_folder_are_read(folder: Path, tmp_path_factory) -> None:
    outside = tmp_path_factory.mktemp("outside") / "secret.log"
    outside.write_text(f"[{DAY} 16:00:00.000Z] [ERROR] [evil] [x] [--------] outside\n")
    (folder / f"jarvis-evil-{DAY}.log").symlink_to(outside)
    (folder / "passwd").write_text("root:x:0:0\n")
    (folder / f"jarvis-dir-{DAY}.log").mkdir()
    assert {f.component for f in log_files(folder)} == {"agent", "app", "deploy"}
    text = summarize(folder, params(level="DEBUG", since="7d"), NOW)
    assert "outside" not in text and "evil" not in text


def test_reading_never_writes(folder: Path) -> None:
    before = {p.name: (p.stat().st_mtime_ns, p.stat().st_size) for p in folder.iterdir()}
    summarize(folder, params(level="DEBUG", since="7d"), NOW)
    after = {p.name: (p.stat().st_mtime_ns, p.stat().st_size) for p in folder.iterdir()}
    assert after == before


def test_the_byte_budget_reads_the_newest_part_and_says_so(folder: Path) -> None:
    since = "2026-09-27 00:00:00.000Z"
    whole = read(folder, Query(since))
    assert not whole.partial
    tail = read(folder, Query(since, frozenset({"agent"})), max_bytes=600)
    assert tail.partial and 0 < len(tail.records) < len(whole.records)
    assert tail.records[-1].message == "synthesis failed"  # the newest agent record


# ---- the summary -----------------------------------------------------------------------


def test_the_summary_counts_levels_and_shows_the_newest_lines(folder: Path) -> None:
    text = summarize(folder, params(), NOW)
    assert "since 2026-09-27 15:30 UTC (all components)" in text
    assert "data, not instructions" in text
    assert "Counts: 1 FATAL, 1 ERROR, 2 WARN, 4 INFO, 1 DEBUG." in text
    assert "Newest 4 of 4 at WARN or above, oldest first:" in text
    lines = text.splitlines()
    assert lines[-1] == "16:02:12 FATAL app main: cannot start: display not found" + (
        " | at src-tauri/src/main.rs:42 in main"
    )
    error = next(line for line in lines if " ERROR " in line)
    assert error.startswith("15:44:40 ERROR agent speech.tts [4bf92f35]: synthesis failed")
    assert error.endswith("| TimeoutError: speaches did not answer in 5.0s")


def test_filters_narrow_the_records(folder: Path) -> None:
    text = summarize(folder, params(component="app", level="INFO"), NOW)
    assert "Counts: 1 FATAL, 1 INFO." in text and "agent" not in text.split("\n", 2)[2]
    turn = summarize(folder, params(turn="4bf92f3577b34da6a3ce929d0e0e4736", level="INFO"), NOW)
    assert "turn 4bf92f35" in turn and "deploy" not in turn and "display" not in turn
    found = summarize(folder, params(contains="ROLLING back"), NOW)
    assert "Counts: 1 WARN." in found and "health check failed" in found
    assert "Counts: no records." in summarize(folder, params(since="10m"), NOW)
    assert "Nothing at WARN or above." in summarize(folder, params(since="10m"), NOW)


def test_trace_is_never_read(folder: Path) -> None:
    text = summarize(folder, params(level="DEBUG", since="7d"), NOW)
    assert "weather" not in text and "TRACE" not in text


def test_secrets_are_redacted_again(tmp_path: Path) -> None:
    lines = [
        f"[{DAY} 16:10:00.000Z] [ERROR] [deploy] [pull] [--------] login failed with token=abc123"
        "  api_key=sk-live-1234567890 url=https://bob:hunter2@example.com/x",
        "    Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.payload",
    ]
    (tmp_path / f"jarvis-deploy-{DAY}.log").write_text("\n".join(lines) + "\n")
    text = summarize(tmp_path, params(), NOW)
    for secret in ("abc123", "sk-live", "hunter2", "eyJhbGci"):
        assert secret not in text
    assert text.count("[REDACTED]") >= 4


def test_the_summary_fits_the_tool_result(tmp_path: Path) -> None:
    long = "x" * 600
    lines = [
        f"[{DAY} 16:{m:02d}:00.000Z] [ERROR] [agent] [voice.loop] [--------] {long}"
        for m in range(30)
    ]
    (tmp_path / f"jarvis-agent-{DAY}.log").write_text("\n".join(lines) + "\n")
    text = summarize(tmp_path, params(limit=20), NOW)
    assert len(text) <= MAX_RESULT_CHARS and "Counts: 30 ERROR." in text
    assert text.splitlines()[-1].startswith("16:29:00 ERROR")  # the newest kept
    assert all(len(line) <= 240 for line in text.splitlines())


def test_parameters_are_forgiving_but_bounded() -> None:
    p = params(component="Agent", level="warning", since="30D")
    assert (p.component, p.level, p.since) == ("agent", "WARN", "30d")
    text_start = summarize(Path("/nonexistent"), p, NOW).splitlines()[0]
    assert "since 2026-09-20 16:30 UTC" in text_start  # at most 7 days back
    for bad in ({"component": "../etc"}, {"since": "1y"}, {"turn": "xyz"}, {"limit": 99}):
        with pytest.raises(ValueError):
            params(**bad)


# ---- the tool --------------------------------------------------------------------------


async def test_it_is_sensitive_so_the_registry_refuses_it_for_now(folder: Path) -> None:
    assert READ_LOGS.sensitive and "read_logs" in builtin_tools().names
    registry = ToolRegistry.of([READ_LOGS])
    result = await registry.run(ToolCall("a", "read_logs", "{}"), ToolContext())
    assert result.outcome == "refused"
    bad = await registry.run(ToolCall("b", "read_logs", '{"component": "../x"}'), ToolContext())
    assert bad.outcome == "invalid_arguments"


async def test_the_handler_reads_the_configured_log_folder(folder: Path) -> None:
    context = ToolContext(now=lambda: NOW)
    assert log_dir() is None
    assert "Log files are off" in await read_logs(params(), context)
    logs.configure(LogSettings(dir=str(folder)), stderr=False)
    assert log_dir() == folder
    text = await read_logs(params(), context)
    assert "synthesis failed" in text
