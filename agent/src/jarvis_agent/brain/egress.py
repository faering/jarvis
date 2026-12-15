"""Which models may read notes: only those on owned devices (until the egress guard, #353).

Notes are ``private`` by default, so they must not reach a cloud model unchecked. What the
hot-path LLM reads also ends up in its reply, and so in the conversation sent to the heavy
LLM: both must be local.
"""

import ipaddress
from urllib.parse import urlsplit

from jarvis_agent.backends.config import BackendSettings, RoleSettings

LOCAL_SUFFIXES = (".local", ".internal", ".ts.net")
TAILNET = ipaddress.ip_network("100.64.0.0/10")  # Tailscale addresses


def all_local(settings: BackendSettings) -> bool:
    """True when every configured LLM runs on an owned device."""
    return all(_local(role) for role in (settings.llm, settings.heavy_llm))


def _local(role: RoleSettings) -> bool:
    if role.backend != "openai":  # mock, or no heavy LLM
        return True
    # A local Ollama can pass a request on to its cloud: those models end in "cloud".
    if (role.model or "").lower().endswith("cloud"):
        return False
    return _local_host(urlsplit(role.base_url or "").hostname or "")


def _local_host(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        # A name without a dot is this machine or a compose service (``ollama``).
        return bool(host) and ("." not in host or host.endswith(LOCAL_SUFFIXES))
    return ip.is_private or ip.is_loopback or (ip.version == 4 and ip in TAILNET)
