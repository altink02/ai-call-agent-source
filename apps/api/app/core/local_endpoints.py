"""Approved-endpoint policy for local AI runtimes (Phase 2).

A "local" provider row must never become an unrestricted server-side request
mechanism: if the API will happily POST prompts to whatever URL an operator
(or a compromised session) saves, the box becomes an SSRF pivot and a silent
data-exfiltration path — exactly what the contract forbids.

Allowed targets for a local endpoint:

* ``http``/``https`` on a **loopback** or **private** literal address
  (127.0.0.0/8, ::1, 10/8, 172.16/12, 192.168/16, fc00::/7);
* the hostnames ``localhost``, ``*.localhost``, ``host.docker.internal``;
* anything listed in ``LOCAL_PROVIDER_EXTRA_HOSTS`` (owner-approved, e.g.
  ``ollama-cpu`` when reached from outside the compose network);
* a hostname that **resolves** to loopback/private addresses (Docker service
  names like ``ollama-cpu`` resolve to 172.x on the compose network).

Everything else — public IPs, unresolvable names, non-HTTP schemes — is
refused with an actionable message. Cloud providers are a separate, disabled
by default path (``external_ai`` flag) and never use this validator.
"""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

#: Hostnames always treated as local (Docker Desktop's host-gateway name included).
_ALWAYS_LOCAL_HOSTS = frozenset({"localhost", "host.docker.internal"})


def _is_local_ip(value: str) -> bool:
    try:
        addr = ipaddress.ip_address(value)
    except ValueError:
        return False
    return addr.is_loopback or addr.is_private


def validate_local_endpoint(url: str, *, extra_hosts: tuple[str, ...] = ()) -> str | None:
    """Return ``None`` when ``url`` is an approved local endpoint, else a reason.

    Scope note: this validates rows that claim to be *local*. Provider types
    marked ``external`` in the SDK catalogue (OpenAI, DeepSeek, Mistral) are
    governed by the ``external_ai`` feature flag instead — they never enter
    this check.
    """
    if not url or not url.strip():
        return "base_url is empty"

    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"}:
        return f"unsupported scheme {parsed.scheme!r} — only http:// or https:// is allowed"

    host = (parsed.hostname or "").lower()
    if not host:
        return "base_url has no host"

    if host in _ALWAYS_LOCAL_HOSTS or host.endswith(".localhost"):
        return None

    extras = {h.strip().lower() for h in extra_hosts if h.strip()}
    if host in extras:
        return None

    # Literal IP? Evaluate it directly (no DNS, no surprises).
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return None if _is_local_ip(host) else (
            f"{host} is a public address — local providers must target loopback/private "
            "addresses, or be listed in LOCAL_PROVIDER_EXTRA_HOSTS"
        )

    # Hostname: resolve and require *every* answer to be local. Fail closed when
    # DNS cannot resolve (runtime not up yet is fine — the owner can add the name
    # to LOCAL_PROVIDER_EXTRA_HOSTS to vouch for it without DNS).
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except OSError:
        return (
            f"cannot resolve {host!r} — start the runtime, or add the host to "
            "LOCAL_PROVIDER_EXTRA_HOSTS if it is a trusted local endpoint"
        )

    addresses = {str(info[4][0]) for info in infos}
    if addresses and all(_is_local_ip(a) for a in addresses):
        return None
    return (
        f"{host!r} resolves to a non-local address ({', '.join(sorted(addresses)[:3])}) — "
        "local providers must target loopback/private addresses"
    )


def is_local_endpoint(url: str, *, extra_hosts: tuple[str, ...] = ()) -> bool:
    return validate_local_endpoint(url, extra_hosts=extra_hosts) is None
