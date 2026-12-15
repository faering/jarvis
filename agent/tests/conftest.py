from datetime import datetime
from pathlib import Path

import pytest
from vaults import put

from jarvis_agent.brain import Brain


@pytest.fixture
def anyio_backend() -> str:
    """Async tests (``pytest.mark.anyio``) run on asyncio only."""
    return "asyncio"


NOW = datetime.fromisoformat("2026-12-15T14:02:37+01:00")


@pytest.fixture
def vault(tmp_path: Path) -> Path:
    put(
        tmp_path,
        "projects/tap-to-talk.md",
        "# Tap to talk\n\nOne press starts listening.\n\n## Decisions\n- Silence ends the turn",
    )
    put(tmp_path, "projects/observatory.md", "# Observatory\n\nLogs, traces and metrics.")
    put(tmp_path, "jarvis/ears.md", "# Ears first\n\nListening comes first.", voice="jarvis")
    put(tmp_path, "people/hidden.md", "# Hidden\n\nListening to zanzibar.", sensitivity="secret")
    put(tmp_path, "templates/session.md", "# Template about listening")
    put(tmp_path, ".obsidian/cache.md", "# Cache about listening")
    (tmp_path / "README.md").write_text("# About listening")
    return tmp_path


@pytest.fixture
def brain(vault: Path) -> Brain:
    return Brain(vault, now=lambda: NOW)
