"""Resolve capabilities at startup: which are enabled, by which provider, and why not.

Never raises for an unsatisfiable capability: it is disabled with a reason (for logs, the
CLI, and later the LLM's self-description, #74). Only config that names an unknown
capability or provider is an error (``ConfigError``), like any other invalid config, and
names the layer it came from (``CapabilityConfig.origin()``, recorded by ``load_config()``).
"""

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from jarvis_agent.capabilities.builtin import BUILTIN
from jarvis_agent.capabilities.manifest import Kind, Manifest, ProviderSpec
from jarvis_agent.config import CapabilityConfig, ConfigError, JarvisConfig
from jarvis_agent.hardware import HardwareStatus
from jarvis_agent.logs import kv
from jarvis_agent.store.config import DOMAINS

log = logging.getLogger(__name__)

ALWAYS_LOCAL_STATE = ("kv", "memory", "notifications")  # Jarvis-owned (ADR 0005)


@dataclass(frozen=True)
class Available:
    """What the lower layers offer. ``missing`` explains absent names, keyed ``kind:name``."""

    hardware: frozenset[str] = frozenset()
    backends: frozenset[str] = frozenset()
    tools: frozenset[str] = frozenset()
    state: frozenset[str] = frozenset()
    missing: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def from_config(
        cls,
        config: JarvisConfig,
        hardware: Mapping[str, HardwareStatus],
        tools: Iterable[str] = (),
    ) -> Available:
        """Mirror what ``build_backends()`` / ``open_state()`` will build from ``config``.

        Mock backends count as available (they are the dev default); vision is always the
        mock until real ones land (#35, #60). ``tools`` comes from MCP discovery (#68).
        """
        why = {f"hardware:{n}": s.reason for n, s in hardware.items() if not s.present}
        backends = {"llm", "stt", "tts", "vision"}
        if config.backend_settings().heavy_llm.backend != "none":
            backends.add("heavy_llm")
        else:
            why["backend:heavy_llm"] = "not configured"
        state = set(ALWAYS_LOCAL_STATE)
        for domain in DOMAINS:
            if (where := getattr(config.store, domain)) == "local":
                state.add(domain)
            else:
                why[f"state:{domain}"] = f"served by {where}"
        return cls(
            hardware=frozenset(n for n, s in hardware.items() if s.present),
            backends=frozenset(backends),
            tools=frozenset(tools),
            state=frozenset(state),
            missing=why,
        )

    def has(self, kind: Kind, name: str) -> bool:
        pool = {
            "hardware": self.hardware,
            "backend": self.backends,
            "tool": self.tools,
            "state": self.state,
        }
        return name in pool[kind]

    def explain(self, kind: Kind, name: str) -> str:
        return f"{kind} {name} ({self.missing.get(f'{kind}:{name}', 'not available')})"


@dataclass(frozen=True)
class Enabled:
    name: str
    provider: ProviderSpec


@dataclass(frozen=True)
class Disabled:
    """``missing``: the unmet requirements as ``kind:name`` keys (every provider's, when none
    was satisfiable); empty when it is off in config. ``describe()`` words them for the
    user (#74)."""

    name: str
    reason: str
    required: bool = False  # configured ``on``, yet unsatisfiable
    missing: tuple[str, ...] = ()


@dataclass(frozen=True)
class CapabilityReport:
    enabled: dict[str, Enabled]
    disabled: dict[str, Disabled]

    @property
    def required_unmet(self) -> list[Disabled]:
        return [d for d in self.disabled.values() if d.required]


def check_config(
    settings: Mapping[str, CapabilityConfig], manifests: Sequence[Manifest] = BUILTIN
) -> list[str]:
    """Problems with the ``capabilities`` config section: unknown names or providers.

    Each names the layer it came from when the config was built by ``load_config()``.
    """
    known = {m.name: m for m in manifests}
    problems = []
    for name, cfg in settings.items():
        if (manifest := known.get(name)) is None:
            problems.append(
                f"capabilities.{name}: unknown capability (known: {', '.join(sorted(known))})"
                + _from(cfg.origin())
            )
            continue
        if bad := [p for p in cfg.prefer if manifest.provider(p) is None]:
            problems.append(
                f"capabilities.{name}.prefer: unknown provider {', '.join(bad)} "
                f"(known: {', '.join(p.name for p in manifest.providers)})"
                + _from(cfg.origin("prefer"))
            )
    return problems


def _from(origin: str | None) -> str:
    return f" (from {origin})" if origin else ""


def resolve(
    available: Available,
    settings: Mapping[str, CapabilityConfig] | None = None,
    manifests: Sequence[Manifest] = BUILTIN,
) -> CapabilityReport:
    """Pick each capability's first satisfiable provider, in configured preference order."""
    settings = settings or {}
    if problems := check_config(settings, manifests):
        raise ConfigError(problems)
    enabled: dict[str, Enabled] = {}
    disabled: dict[str, Disabled] = {}
    for manifest in manifests:
        cfg = settings.get(manifest.name, CapabilityConfig())
        outcome = _resolve_one(manifest, cfg, available)
        if isinstance(outcome, Enabled):
            enabled[manifest.name] = outcome
            continue
        disabled[manifest.name] = outcome
        if outcome.required:
            log.warning(
                "capability on but unavailable",
                extra=kv(capability=manifest.name, reason=outcome.reason),
            )
        else:
            log.info(
                "capability disabled", extra=kv(capability=manifest.name, reason=outcome.reason)
            )
    return CapabilityReport(enabled, disabled)


def _resolve_one(
    manifest: Manifest, cfg: CapabilityConfig, available: Available
) -> Enabled | Disabled:
    if cfg.enabled == "off":
        return Disabled(manifest.name, "off in config")
    required = cfg.enabled == "on"
    if base := _unmet(manifest.requires.items(), available):
        reason = "missing " + ", ".join(available.explain(*key) for key in base)
        return Disabled(manifest.name, reason, required, _keys(base))
    order = cfg.prefer or tuple(p.name for p in manifest.providers)
    tried = []
    missing: list[tuple[Kind, str]] = []
    for name in order:
        provider = manifest.provider(name)
        assert provider is not None  # check_config
        if not (unmet := _unmet(provider.requires.items(), available)):
            return Enabled(manifest.name, provider)
        tried.append(f"{name}: missing {', '.join(available.explain(*key) for key in unmet)}")
        missing += [key for key in unmet if key not in missing]
    reason = "no provider available (" + "; ".join(tried) + ")"
    return Disabled(manifest.name, reason, required, _keys(missing))


def _unmet(reqs: Iterable[tuple[Kind, str]], available: Available) -> list[tuple[Kind, str]]:
    return [(kind, name) for kind, name in reqs if not available.has(kind, name)]


def _keys(unmet: Iterable[tuple[Kind, str]]) -> tuple[str, ...]:
    return tuple(f"{kind}:{name}" for kind, name in unmet)
