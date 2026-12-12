"""The log budget watcher (#150), against a fake folder and clock."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jarvis_agent.config import ConfigError, load_config
from jarvis_agent.logs import LogSettings
from jarvis_agent.logs.files import MIB
from jarvis_agent.logs.watch import GIB, Alert, LogBudgetWatcher, measure

pytestmark = pytest.mark.anyio

TODAY = "2026-12-12"


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 12, 12, 23, 59, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


def _write(folder: Path, name: str, size: int) -> None:
    (folder / name).write_bytes(b"x" * size)


def _watcher(folder: Path, clock: Clock | None = None) -> LogBudgetWatcher:
    # Folder budget 1000 bytes, daily cap 100 bytes: alert at 80%, clear below 70%.
    return LogBudgetWatcher(folder, budget=1000, daily_cap=100, clock=clock or Clock())


def test_measure_counts_only_log_files_and_today_per_component(tmp_path: Path) -> None:
    _write(tmp_path, f"jarvis-agent-{TODAY}.log", 50)
    _write(tmp_path, "jarvis-agent-2026-12-11.log", 300)
    _write(tmp_path, f"jarvis-app-{TODAY}.log", 20)
    _write(tmp_path, "notes.txt", 999)
    usage = measure(tmp_path, TODAY, budget=1000, daily_cap=100)
    assert [(u.scope, u.used, u.budget) for u in usage] == [
        ("folder", 370, 1000),
        ("agent", 50, 100),
        ("app", 20, 100),
    ]


async def test_folder_alert_once_then_again_after_dropping_below_clear(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="jarvis_agent.logs.watch")
    watcher = _watcher(tmp_path)
    heard: list[Alert] = []
    watcher.subscribe(heard.append)
    _write(tmp_path, "jarvis-agent-2026-12-01.log", 790)
    assert await watcher.check() == []

    _write(tmp_path, "jarvis-agent-2026-12-01.log", 800)
    [alert] = await watcher.check()
    assert alert == Alert("log_budget", "Logs are at 80% of their 0 GiB budget.", "folder")
    assert heard == [alert] and watcher.active == [alert]
    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert [r.getMessage() for r in warnings] == ["log budget at 80%"]
    assert warnings[0].attributes == {"scope": "folder", "used_mb": 0, "budget_mb": 0, "pct": 80.0}

    _write(tmp_path, "jarvis-agent-2026-12-01.log", 950)
    assert await watcher.check() == []  # still active: no repeat
    _write(tmp_path, "jarvis-agent-2026-12-01.log", 700)
    assert await watcher.check() == [] and watcher.active == [alert]  # 70% is not below 70%
    _write(tmp_path, "jarvis-agent-2026-12-01.log", 699)
    cleared = replace(alert, active=False)  # same code and message: the app drops it
    assert await watcher.check() == [cleared] and watcher.active == []
    assert heard == [alert, cleared]
    assert await watcher.check() == []  # cleared once
    _write(tmp_path, "jarvis-agent-2026-12-01.log", 850)
    assert len(await watcher.check()) == 1 and len(heard) == 3


async def test_daily_cap_alert_per_component_and_a_new_day_clears_it(tmp_path: Path) -> None:
    clock = Clock()
    watcher = _watcher(tmp_path, clock)
    _write(tmp_path, f"jarvis-app-{TODAY}.log", 85)
    _write(tmp_path, f"jarvis-agent-{TODAY}.log", 10)
    [alert] = await watcher.check()
    assert alert.scope == "app"
    assert alert.message == "Today's app log is at 85% of its 0 MiB daily cap."

    clock.now = datetime(2026, 12, 13, 0, 1, tzinfo=UTC)  # UTC midnight: today's file is new
    assert await watcher.check() == [replace(alert, active=False)] and watcher.active == []
    _write(tmp_path, "jarvis-app-2026-12-13.log", 90)
    assert [a.scope for a in await watcher.check()] == ["app"]


async def test_messages_use_the_configured_units(tmp_path: Path) -> None:
    watcher = LogBudgetWatcher(tmp_path, budget=20 * GIB, daily_cap=500 * MIB, clock=Clock())
    with (tmp_path / f"jarvis-agent-{TODAY}.log").open("wb") as f:
        f.truncate(450 * MIB)  # sparse: no real disk use
    [alert] = await watcher.check()
    assert alert.message == "Today's agent log is at 90% of its 500 MiB daily cap."


async def test_an_unreadable_folder_warns_once_and_retries(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="jarvis_agent.logs.watch")
    watcher = _watcher(tmp_path / "missing")
    assert await watcher.check() == [] and await watcher.check() == []
    assert [r.getMessage() for r in caplog.records] == ["cannot read the log folder"]
    (tmp_path / "missing").mkdir()
    _write(tmp_path / "missing", "jarvis-agent-2026-12-01.log", 900)
    assert len(await watcher.check()) == 1


async def test_runs_every_interval_until_closed(tmp_path: Path) -> None:
    watcher = LogBudgetWatcher(tmp_path, budget=1000, daily_cap=100, interval_s=0.01)
    heard: list[Alert] = []
    watcher.subscribe(heard.append)
    watcher.start()
    _write(tmp_path, "jarvis-agent-2026-12-01.log", 900)
    for _ in range(200):
        if heard:
            break
        await asyncio.sleep(0.01)
    await watcher.aclose()
    assert [a.scope for a in heard] == ["folder"]


def test_settings_and_config(tmp_path: Path) -> None:
    assert LogBudgetWatcher.from_settings(LogSettings()) is None  # stderr only: nothing to watch
    watcher = LogBudgetWatcher.from_settings(LogSettings(dir=str(tmp_path)))
    assert watcher is not None
    assert (watcher.budget, watcher.daily_cap) == (20 * GIB, 500 * MIB)
    assert (watcher.alert_pct, watcher.clear_pct, watcher.interval_s) == (80, 70, 60)

    local = tmp_path / "jarvis.toml"
    local.write_text("[logging]\nbudget_gb = 10\nalert_pct = 90\nclear_pct = 75\n")
    config = load_config({"JARVIS_CONFIG": str(local)})
    assert (config.logging.budget_gb, config.logging.alert_pct) == (10, 90)
    local.write_text("[logging]\nalert_pct = 70\nclear_pct = 70\n")
    with pytest.raises(ConfigError, match="clear_pct must be below alert_pct"):
        load_config({"JARVIS_CONFIG": str(local)})


def test_ws_client_gets_active_alerts_on_connect_and_new_ones_live(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JARVIS_STATE_DB", ":memory:")
    for role in ("LLM", "STT", "TTS", "HEAVY_LLM"):
        monkeypatch.setenv(f"JARVIS_{role}_BACKEND", "mock")
    monkeypatch.setenv("JARVIS_LOG_DIR", str(tmp_path))
    from jarvis_agent.main import app

    with TestClient(app) as client:
        watcher = client.app.state.runtime.logs
        assert isinstance(watcher, LogBudgetWatcher)
        client.portal.call(watcher.aclose)  # stop the timer: the test runs the checks
        # The folder also holds this process's own log file for today.
        watcher.budget, watcher.daily_cap = 10**6, 10**9
        _write(tmp_path, "jarvis-app-2026-12-01.log", 900_000)
        assert client.portal.call(watcher.check)
        with client.websocket_connect("/ws") as ws:
            assert [ws.receive_json()["type"] for _ in range(2)] == ["hello", "state"]
            frame = ws.receive_json()
            assert frame["type"] == "alert" and frame["id"] is None
            assert frame["payload"].keys() == {"code", "message"}
            assert frame["payload"]["code"] == "log_budget"
            assert frame["payload"]["message"].startswith("Logs are at 90% of their")
            watcher.daily_cap = 100  # today's agent file (this process's log) is over it
            assert client.portal.call(watcher.check)
            frame = ws.receive_json()
            assert frame["type"] == "alert" and "agent log" in frame["payload"]["message"]
            watcher.daily_cap = 10**9  # back under: the client hears the alert is over
            assert client.portal.call(watcher.check)
            frame = ws.receive_json()
            assert frame["type"] == "alert" and frame["payload"]["active"] is False
            assert "agent log" in frame["payload"]["message"]
