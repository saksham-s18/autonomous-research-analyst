"""Table-driven SSRF corpus for the outbound URL guard."""

from __future__ import annotations

import socket

import pytest

from app.tools.url_guard import (
    PinnedRequest,
    UnsafeUrlError,
    UrlGuard,
    is_blocked_address,
)

PUBLIC_IPV4 = "93.184.216.34"
PUBLIC_IPV6 = "2606:4700:4700::1111"

# (url, expected rejection reason)
BLOCKED_URLS: list[tuple[str, str]] = [
    # Non-HTTP schemes and malformed URLs
    ("file:///etc/passwd", "unsupported_scheme"),
    ("ftp://example.com/export", "unsupported_scheme"),
    ("gopher://example.com/", "unsupported_scheme"),
    ("javascript:alert(1)", "unsupported_scheme"),
    ("data:text/html,<script>alert(1)</script>", "unsupported_scheme"),
    ("ws://example.com/socket", "unsupported_scheme"),
    ("//example.com/protocol-relative", "unsupported_scheme"),
    ("example.com/no-scheme", "unsupported_scheme"),
    ("http://", "missing_host"),
    ("https:///path-only", "missing_host"),
    ("", "invalid_url"),
    ("   ", "invalid_url"),
    ("http://example.com/has space", "invalid_url"),
    ("http://example.com/\x00truncated", "invalid_url"),
    ("http://" + ("a" * 260) + ".com/", "invalid_host"),
    # Embedded credentials
    ("http://user:password@example.com/", "credentials_in_url"),
    ("https://user@example.com/", "credentials_in_url"),
    # Loopback / unspecified
    ("http://127.0.0.1/", "blocked_address"),
    ("http://127.1.2.3/", "blocked_address"),
    ("http://0.0.0.0/", "blocked_address"),
    ("http://[::1]/", "blocked_address"),
    ("http://[::]/", "blocked_address"),
    ("http://localhost/", "blocked_host"),
    ("http://LOCALHOST./", "blocked_host"),
    ("http://api.localhost/", "blocked_host"),
    ("http://127。0。0。1/", "blocked_address"),
    # Private, CGNAT, link-local and cloud metadata
    ("http://10.0.0.5/", "blocked_address"),
    ("http://172.16.0.1/", "blocked_address"),
    ("http://172.31.255.255/", "blocked_address"),
    ("http://192.168.1.1/", "blocked_address"),
    ("http://100.64.0.1/", "blocked_address"),
    ("http://169.254.169.254/latest/meta-data/", "blocked_address"),
    ("http://169.254.1.1/", "blocked_address"),
    ("http://192.0.0.1/", "blocked_address"),
    ("http://198.18.0.1/", "blocked_address"),
    # Multicast / reserved / broadcast
    ("http://224.0.0.1/", "blocked_address"),
    ("http://240.0.0.1/", "blocked_address"),
    ("http://255.255.255.255/", "blocked_address"),
    # IPv6 private, link-local, multicast, documentation, transition forms
    ("http://[fe80::1]/", "blocked_address"),
    ("http://[fc00::1]/", "blocked_address"),
    ("http://[fd12:3456::1]/", "blocked_address"),
    ("http://[ff02::1]/", "blocked_address"),
    ("http://[2001:db8::1]/", "blocked_address"),
    ("http://[::ffff:127.0.0.1]/", "blocked_address"),
    ("http://[::ffff:10.0.0.1]/", "blocked_address"),
    ("http://[64:ff9b::7f00:1]/", "blocked_address"),
    # Ambiguous numeric hosts that evade dotted-quad checks
    ("http://2130706433/", "ambiguous_host"),
    ("http://0x7f000001/", "ambiguous_host"),
    ("http://0177.0.0.1/", "ambiguous_host"),
    ("http://127.1/", "ambiguous_host"),
    # Port policy
    ("http://example.com:8080/", "blocked_port"),
    ("http://example.com:22/", "blocked_port"),
    ("http://example.com:0/", "blocked_port"),
    ("http://example.com:99999/", "invalid_port"),
]


async def _public_resolver(_host: str, _port: int) -> list[str]:
    return [PUBLIC_IPV4]


@pytest.mark.parametrize(("url", "reason"), BLOCKED_URLS)
@pytest.mark.asyncio
async def test_guard_rejects_blocked_urls(url: str, reason: str) -> None:
    guard = UrlGuard(resolver=_public_resolver)

    with pytest.raises(UnsafeUrlError) as exc_info:
        await guard.prepare(url)

    assert exc_info.value.reason == reason


ALLOWED_URLS: list[tuple[str, str, str, str]] = [
    # (input url, expected pinned url, expected Host header, expected SNI)
    (
        "https://example.com",
        f"https://{PUBLIC_IPV4}/",
        "example.com",
        "example.com",
    ),
    (
        "https://Example.COM/report?q=1#section",
        f"https://{PUBLIC_IPV4}/report?q=1",
        "example.com",
        "example.com",
    ),
    (
        "https://example.com./trailing-dot",
        f"https://{PUBLIC_IPV4}/trailing-dot",
        "example.com",
        "example.com",
    ),
    (
        "http://example.com:80/explicit-default",
        f"http://{PUBLIC_IPV4}/explicit-default",
        "example.com",
        "",
    ),
    (
        "https://example.com:443/a",
        f"https://{PUBLIC_IPV4}/a",
        "example.com",
        "example.com",
    ),
    (
        "https://bücher.example/a",
        f"https://{PUBLIC_IPV4}/a",
        "xn--bcher-kva.example",
        "xn--bcher-kva.example",
    ),
    (
        "https://1.1.1.1/dns",
        "https://1.1.1.1/dns",
        "1.1.1.1",
        "",
    ),
    (
        f"https://[{PUBLIC_IPV6}]/v6",
        f"https://[{PUBLIC_IPV6}]/v6",
        f"[{PUBLIC_IPV6}]",
        "",
    ),
]


@pytest.mark.parametrize(
    ("url", "pinned_url", "host_header", "sni"),
    ALLOWED_URLS,
)
@pytest.mark.asyncio
async def test_guard_pins_allowed_urls(
    url: str,
    pinned_url: str,
    host_header: str,
    sni: str,
) -> None:
    guard = UrlGuard(
        resolver=_public_resolver,
        allowed_ports={80, 443},
    )

    pinned = await guard.prepare(url)

    assert isinstance(pinned, PinnedRequest)
    assert pinned.url == pinned_url
    assert pinned.host_header == host_header
    assert (pinned.sni_hostname or "") == sni
    assert pinned.extensions == ({"sni_hostname": sni} if sni else {})


@pytest.mark.asyncio
async def test_guard_keeps_non_default_allowed_port() -> None:
    guard = UrlGuard(allowed_ports={80, 443, 8443}, resolver=_public_resolver)

    pinned = await guard.prepare("https://example.com:8443/custom")

    assert pinned.url == f"https://{PUBLIC_IPV4}:8443/custom"
    assert pinned.host_header == "example.com:8443"
    assert pinned.port == 8443


@pytest.mark.asyncio
async def test_guard_rejects_when_any_dns_answer_is_private() -> None:
    async def mixed_resolver(_host: str, _port: int) -> list[str]:
        return [PUBLIC_IPV4, "127.0.0.1"]

    guard = UrlGuard(resolver=mixed_resolver)

    with pytest.raises(UnsafeUrlError) as exc_info:
        await guard.prepare("https://example.com/")

    assert exc_info.value.reason == "blocked_address"


@pytest.mark.asyncio
async def test_guard_rejects_private_only_ipv6_answer() -> None:
    async def v6_private(_host: str, _port: int) -> list[str]:
        return ["fd00::1"]

    guard = UrlGuard(resolver=v6_private)

    with pytest.raises(UnsafeUrlError) as exc_info:
        await guard.prepare("https://example.com/")

    assert exc_info.value.reason == "blocked_address"


@pytest.mark.asyncio
async def test_guard_rejects_empty_dns_answer() -> None:
    async def empty(_host: str, _port: int) -> list[str]:
        return []

    guard = UrlGuard(resolver=empty)

    with pytest.raises(UnsafeUrlError) as exc_info:
        await guard.prepare("https://example.com/")

    assert exc_info.value.reason == "dns_resolution_failed"


@pytest.mark.asyncio
async def test_guard_maps_resolver_failure_to_dns_error() -> None:
    async def failing(_host: str, _port: int) -> list[str]:
        raise socket.gaierror("no such host")

    guard = UrlGuard(resolver=failing)

    with pytest.raises(UnsafeUrlError) as exc_info:
        await guard.prepare("https://does-not-resolve.example/")

    assert exc_info.value.reason == "dns_resolution_failed"


@pytest.mark.asyncio
async def test_guard_rejects_rebinding_between_lookups() -> None:
    """A second resolution that flips to a private address must be rejected."""

    answers = [[PUBLIC_IPV4], ["169.254.169.254"]]
    calls: list[str] = []

    async def rebinding_resolver(host: str, _port: int) -> list[str]:
        calls.append(host)
        return answers[len(calls) - 1]

    guard = UrlGuard(resolver=rebinding_resolver)

    first = await guard.prepare("https://example.com/")
    assert first.ip_address == PUBLIC_IPV4

    with pytest.raises(UnsafeUrlError) as exc_info:
        await guard.prepare("https://example.com/next-hop")

    assert exc_info.value.reason == "blocked_address"
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_private_networks_allowed_only_by_explicit_opt_in() -> None:
    guard = UrlGuard(
        allow_private_networks=True,
        allowed_ports={80, 443, 8000},
    )

    pinned = await guard.prepare("http://127.0.0.1:8000/health")

    assert pinned.ip_address == "127.0.0.1"
    assert pinned.url == "http://127.0.0.1:8000/health"
    assert pinned.host_header == "127.0.0.1:8000"


@pytest.mark.parametrize(
    ("address", "blocked"),
    [
        ("8.8.8.8", False),
        ("1.1.1.1", False),
        (PUBLIC_IPV6, False),
        ("10.1.2.3", True),
        ("100.64.0.1", True),
        ("127.0.0.1", True),
        ("169.254.169.254", True),
        ("192.168.0.1", True),
        ("198.18.0.1", True),
        ("::1", True),
        ("fe80::1", True),
        ("fc00::1", True),
        ("::ffff:10.0.0.1", True),
        ("not-an-ip", True),
    ],
)
def test_is_blocked_address(address: str, blocked: bool) -> None:
    assert is_blocked_address(address) is blocked
