"""The LLM's self-description from the resolved capabilities (#74)."""

import pytest
from fastapi.testclient import TestClient
from test_runtime import agent_env  # noqa: F401 (a fixture)

import jarvis_agent.tools.builtin as builtin
from jarvis_agent.capabilities import (
    BUILTIN,
    Available,
    CapabilityReport,
    Disabled,
    describe,
    issue_draft,
    reasons,
    resolve,
)
from jarvis_agent.config import CapabilityConfig, load_config
from jarvis_agent.hardware import HARDWARE, HardwareStatus
from jarvis_agent.loop.voice import DEFAULT_SYSTEM_PROMPT
from jarvis_agent.main import app
from jarvis_agent.runtime import Runtime, _tools, system_prompt
from jarvis_agent.tools import Tool
from jarvis_agent.tools.builtin import NoParams, current_time

# The description goes into every hot prompt: about 4 characters per token (qwen2.5
# measured 69 tokens for 287 characters), so this is roughly a 100 token ceiling.
MAX_CHARS = 400


def report(*present: str, env: dict[str, str] | None = None) -> CapabilityReport:
    hardware = {n: HardwareStatus(n in present, "not detected") for n in HARDWARE}
    return resolve(Available.from_config(load_config(env or {}), hardware))


def test_off_device_says_what_works_and_why_the_rest_does_not() -> None:
    assert describe(report()) == (
        "You can now: take notes, keep a todo list and manage the calendar. "
        "You can't now: listen and talk back (no microphone, no speaker); "
        "see (no camera, no AI accelerator); "
        "think harder with a larger model (no larger model set up). If asked for one, say why."
    )


def test_everything_on_has_no_cant_sentence() -> None:
    hardware = ("mic", "speaker", "imx500", "hailo")
    text = describe(report(*hardware, env={"JARVIS_HEAVY_LLM_BACKEND": "mock"}))
    assert "can't" not in text
    assert text.startswith("You can now: listen and talk back, see, take notes")


def test_a_store_domain_elsewhere_names_the_home_server() -> None:
    off = report(env={"JARVIS_NOTES_PROVIDER": "faelab"}).disabled["notes"]
    assert reasons(off) == ["the home server isn't connected"]


def test_off_in_config_is_switched_off() -> None:
    hardware = {n: HardwareStatus(True, "on") for n in HARDWARE}
    settings = {"voice": CapabilityConfig(enabled="off")}
    off = resolve(Available.from_config(load_config({}), hardware), settings).disabled["voice"]
    assert reasons(off) == ["switched off"]


def test_unknown_requirements_still_read_as_words() -> None:
    off = Disabled("x", "missing", missing=("tool:weather.now", "backend:stt", "state:kv"))
    assert reasons(off) == ["no weather.now tool", "no stt model"]


def test_stays_short() -> None:
    assert len(describe(report())) <= MAX_CHARS
    # Even with every reason on every capability, it stays a few sentences.
    missing = tuple(f"hardware:{n}" for n in HARDWARE) + ("backend:heavy_llm",)
    worst = CapabilityReport(
        {}, {m.name: Disabled(m.name, "missing", missing=missing) for m in BUILTIN}
    )
    assert len(describe(worst)) <= MAX_CHARS * 3


def test_issue_draft_for_an_unmet_capability() -> None:
    draft = issue_draft(report().disabled["vision"])
    assert draft.title == "Capability vision: no camera, no AI accelerator"
    assert "Jarvis can't see on this device: no camera, no AI accelerator." in draft.body
    assert "- `hardware:imx500`" in draft.body
    assert draft.labels == ("type:feature",)


# ---- startup wiring ----------------------------------------------------------------------


def test_the_system_prompt_carries_the_self_description() -> None:
    assert system_prompt(None) == DEFAULT_SYSTEM_PROMPT
    assert system_prompt(report()) == f"{DEFAULT_SYSTEM_PROMPT} {describe(report())}"


def test_the_runtime_offers_only_tools_whose_capabilities_are_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    look = Tool("look", "Look through the camera.", NoParams, current_time, requires=("vision",))
    monkeypatch.setattr(builtin, "BUILTIN", (*builtin.BUILTIN, look))
    config = load_config({"JARVIS_TOOLS": "on"})
    without = _tools(config, report())
    assert without is not None and "look" not in without.names
    assert "current_time" in without.names
    with_camera = _tools(config, report("imx500"))
    assert with_camera is not None and "look" in with_camera.names


@pytest.mark.usefixtures("agent_env")
def test_startup_resolves_the_capabilities() -> None:
    with TestClient(app):
        runtime: Runtime = app.state.runtime
        assert runtime.capabilities is not None
        assert "voice" in runtime.capabilities.disabled  # JARVIS_HW_MIC=off
        assert "listen and talk back (no microphone" in runtime.loop._system_prompt
