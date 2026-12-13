"""Jarvis's self-description for the LLM, from the resolved capabilities (#74).

``describe()`` turns a ``CapabilityReport`` into two short sentences for the system prompt:
what Jarvis can do now, and what it can't, with plain reasons the user understands ("no
camera"), so the model never promises a camera that isn't there. It goes into every hot
prompt, so it stays short: measured with the qwen2.5 tokenizer, 49 tokens on a Pi with
mic, speaker, camera and NPU, 62 on a laptop, 69 with notes on an unreachable home server
(``test_describe.py`` caps the length).

``issue_draft()`` turns an unmet capability into a new-issue draft: the hook for the
self-extension pipeline, which files or proposes it later.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from jarvis_agent.capabilities.builtin import BUILTIN
from jarvis_agent.capabilities.manifest import Manifest
from jarvis_agent.capabilities.resolver import CapabilityReport, Disabled

# Unmet requirements (``kind:name``) in words. Anything else falls back to ``_plain()``.
PLAIN: dict[str, str] = {
    "hardware:hailo": "no AI accelerator",
    "hardware:imx500": "no camera",
    "hardware:mic": "no microphone",
    "hardware:speaker": "no speaker",
    "hardware:display": "no screen",
    "backend:heavy_llm": "no larger model set up",
}
OFF = "switched off"


def reasons(disabled: Disabled) -> list[str]:
    """Why ``disabled`` is unavailable, in plain words, without repeats."""
    if not disabled.missing:
        return [OFF] if disabled.reason == "off in config" else [disabled.reason]
    words = [_plain(key) for key in disabled.missing]
    # A store domain served elsewhere also misses its tool: the tool says why.
    found = [w for w in words if w is not None] or ["its data is kept elsewhere"]
    return list(dict.fromkeys(found))


def describe(report: CapabilityReport, manifests: Sequence[Manifest] = BUILTIN) -> str:
    """The self-description: "You can now: ... You can't now: ... (why)."."""
    summary = {m.name: m.summary or m.description for m in manifests}
    can = [summary.get(name, name) for name in report.enabled]
    cant = [
        f"{summary.get(name, name)} ({', '.join(reasons(off))})"
        for name, off in report.disabled.items()
    ]
    parts = []
    if can:
        parts.append(f"You can now: {_listed(can)}.")
    if cant:
        parts.append(f"You can't now: {'; '.join(cant)}. If asked for one, say why.")
    return " ".join(parts)


@dataclass(frozen=True)
class IssueDraft:
    title: str
    body: str
    labels: tuple[str, ...] = ("type:feature",)


def issue_draft(disabled: Disabled, manifests: Sequence[Manifest] = BUILTIN) -> IssueDraft:
    """A new-issue draft for an unmet capability (the self-extension hook, #74)."""
    manifest = next((m for m in manifests if m.name == disabled.name), None)
    what = (manifest.summary or manifest.description) if manifest is not None else disabled.name
    why = ", ".join(reasons(disabled))
    missing = "\n".join(f"- `{key}`" for key in disabled.missing) or "- (off in config)"
    body = (
        f"## Summary\nJarvis can't {what} on this device: {why}.\n\n"
        f"## Unmet requirements\n{missing}\n\n"
        f"Resolver: {disabled.reason}\n\n"
        f"## Meta\n- Type: feature\n- Drafted from the capability report (#74)\n"
    )
    return IssueDraft(f"Capability {disabled.name}: {why}", body)


def _plain(key: str) -> str | None:
    if key in PLAIN:
        return PLAIN[key]
    kind, _, name = key.partition(":")
    if kind == "tool":
        source, _, _ = name.partition(".")
        return "the home server isn't connected" if source == "faelab" else f"no {name} tool"
    if kind == "backend":
        return f"no {name} model"
    if kind == "hardware":
        return f"no {name}"
    return None  # state: explained by the tool that would serve it, if any


def _listed(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"
