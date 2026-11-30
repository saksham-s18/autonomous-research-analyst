"""SSRF protection for outbound source fetching.

Threat model
------------
Research questions and search results are untrusted input. A URL may point at
the loopback interface, a private network, a cloud metadata endpoint, or a
public hostname whose DNS answer changes between validation and connection
(DNS rebinding). This module provides a single choke point that:

* accepts only ``http``/``https`` with an explicit, allow-listed port,
* rejects credentials embedded in the URL,
* rejects ambiguous numeric host encodings (``2130706433``, ``0x7f000001``,
  ``0177.0.0.1``) that bypass naive string checks,
* resolves the hostname and validates *every* returned address against a
  blocklist of loopback, private, link-local, CGNAT, multicast, reserved and
  documentation ranges,
* pins the connection to a vetted address while preserving the original
  hostname for the ``Host`` header and TLS SNI, so certificate and hostname
  verification are unchanged,
* is re-run for every redirect hop by :mod:`app.tools.http_fetcher`.

Pinning closes the rebinding window: the address that was validated is the
address that is connected to. TLS continues to verify the certificate against
the original hostname because the HTTP client receives that hostname as the
SNI server name.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field
from urllib.parse import urlsplit, urlunsplit

import httpx

ALLOWED_SCHEMES = frozenset({"http", "https"})
DEFAULT_ALLOWED_PORTS = frozenset({80, 443})

MAX_URL_LENGTH = 2048
MAX_HOST_LENGTH = 253

_BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "metadata",
        "metadata.google.internal",
        "instance-data",
    }
)

# Hostnames that must never be reachable, expressed as networks so that every
# address family and every alias form is covered.
_BLOCKED_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in (
        # IPv4
        "0.0.0.0/8",           # "this" network
        "10.0.0.0/8",          # private
        "100.64.0.0/10",       # carrier-grade NAT
        "127.0.0.0/8",         # loopback
        "169.254.0.0/16",      # link-local, cloud metadata
        "172.16.0.0/12",       # private
        "192.0.0.0/24",        # IETF protocol assignments
        "192.0.2.0/24",        # documentation
        "192.168.0.0/16",      # private
        "198.18.0.0/15",       # benchmarking
        "198.51.100.0/24",     # documentation
        "203.0.113.0/24",      # documentation
        "224.0.0.0/4",         # multicast
        "240.0.0.0/4",         # reserved
        "255.255.255.255/32",  # broadcast
        # IPv6
        "::/128",              # unspecified
        "::1/128",             # loopback
        "64:ff9b::/96",        # NAT64 (can embed private IPv4)
        "2001:db8::/32",       # documentation
        "2002::/16",           # 6to4
        "fc00::/7",            # unique local
        "fe80::/10",           # link-local
        "ff00::/8",            # multicast
    )
)

_IDEOGRAPHIC_DOTS = str.maketrans(
    {
        "\u3002": ".",  # ideographic full stop
        "\uff0e": ".",  # fullwidth full stop
        "\uff61": ".",  # halfwidth ideographic full stop
    }
)

_HEX_IPV4_RE = re.compile(r"0[xX][0-9a-fA-F]+")
_DIGITS_RE = re.compile(r"[0-9]+")


class UrlGuardError(httpx.RequestError):
    """Base error for URLs rejected or aborted by fetch policy.

    Subclasses :class:`httpx.RequestError` so existing fetch error handling
    keeps working; the ``reason`` attribute lets callers classify the failure
    without parsing the message.
    """

    reason = "blocked_url"
    user_message = "Source URL was rejected by the fetch security policy."

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or self.user_message)


class UnsafeUrlError(UrlGuardError):
    """A URL failed structural or address validation."""

    def __init__(self, reason: str, detail: str) -> None:
        self.reason = reason
        super().__init__(f"Unsafe source URL ({reason}): {detail}")


class ResponseTooLargeError(UrlGuardError):
    """The response exceeded the configured byte budget."""

    reason = "response_too_large"
    user_message = "Source response exceeded the maximum allowed size."


class UnsupportedContentTypeError(UrlGuardError):
    """The response declared a non-textual content type."""

    reason = "unsupported_content_type"
    user_message = "Source returned an unsupported content type."


class TooManyRedirectsError(UrlGuardError):
    """The redirect chain exceeded the configured hop limit."""

    reason = "too_many_redirects"
    user_message = "Source redirected too many times."


class UnsupportedContentEncodingError(UrlGuardError):
    """The response declared a content encoding the fetcher cannot decode."""

    reason = "unsupported_content_encoding"
    user_message = "Source response used an unsupported content encoding."


class ResponseDecodingError(UrlGuardError):
    """The compressed response body could not be decoded."""

    reason = "invalid_response_encoding"
    user_message = "Source response body could not be decoded."


Resolver = Callable[[str, int], Awaitable[Sequence[str]]]


async def default_resolver(host: str, port: int) -> list[str]:
    """Resolve ``host`` to every address the system resolver returns."""

    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(
        host,
        port,
        type=socket.SOCK_STREAM,
    )

    addresses: list[str] = []
    for info in infos:
        address = info[4][0]
        if address not in addresses:
            addresses.append(address)

    return addresses


def is_blocked_address(address: str) -> bool:
    """Return whether an IP address is outside the public internet."""

    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return True

    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped

    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    ):
        return True

    return any(ip in network for network in _BLOCKED_NETWORKS)


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def _looks_like_obfuscated_ip(host: str) -> bool:
    """Detect numeric host encodings that bypass dotted-quad checks."""

    if not host:
        return False

    if _DIGITS_RE.fullmatch(host) or _HEX_IPV4_RE.fullmatch(host):
        return True

    labels = host.split(".")

    if any(_HEX_IPV4_RE.fullmatch(label) for label in labels):
        return True

    if all(_DIGITS_RE.fullmatch(label) for label in labels):
        # Canonical dotted-quads are handled earlier as IP literals, so a
        # numeric host here is either short-form (127.1), octal (0177.0.0.1)
        # or otherwise non-canonical.
        if len(labels) != 4:
            return True
        return any(len(label) > 1 and label.startswith("0") for label in labels)

    return False


def _normalize_host(raw_host: str) -> str:
    host = raw_host.translate(_IDEOGRAPHIC_DOTS).strip()

    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]

    host = host.rstrip(".").lower()

    if not host:
        raise UnsafeUrlError("missing_host", "URL has no hostname.")

    if "%" in host:
        raise UnsafeUrlError("invalid_host", "Scoped addresses are not allowed.")

    if len(host) > MAX_HOST_LENGTH:
        raise UnsafeUrlError("invalid_host", "Hostname is too long.")

    if any(character.isspace() for character in host):
        raise UnsafeUrlError("invalid_host", "Hostname contains whitespace.")

    return host


def _format_host_header(hostname: str, port: int, default_port: int) -> str:
    rendered = f"[{hostname}]" if ":" in hostname else hostname
    if port == default_port:
        return rendered
    return f"{rendered}:{port}"


@dataclass(frozen=True)
class PinnedRequest:
    """A validated request bound to a specific, vetted address."""

    url: str
    host_header: str
    sni_hostname: str | None
    scheme: str
    host: str
    port: int
    ip_address: str
    extensions: dict[str, str] = field(default_factory=dict)


class UrlGuard:
    """Validate outbound URLs and pin them to vetted addresses."""

    def __init__(
        self,
        *,
        allowed_ports: Iterable[int] = DEFAULT_ALLOWED_PORTS,
        allow_private_networks: bool = False,
        resolver: Resolver | None = None,
        max_url_length: int = MAX_URL_LENGTH,
    ) -> None:
        self.allowed_ports = frozenset(allowed_ports)
        self.allow_private_networks = allow_private_networks
        self._resolver = resolver or default_resolver
        self.max_url_length = max_url_length

    async def prepare(self, url: str) -> PinnedRequest:
        """Validate ``url`` and return a request pinned to a vetted address."""

        candidate = url.strip()

        if not candidate:
            raise UnsafeUrlError("invalid_url", "URL is empty.")

        if len(candidate) > self.max_url_length:
            raise UnsafeUrlError("url_too_long", "URL exceeds the length limit.")

        if any(
            character.isspace() or ord(character) < 0x20
            for character in candidate
        ):
            raise UnsafeUrlError("invalid_url", "URL contains control characters.")

        try:
            parsed = urlsplit(candidate)
        except ValueError as exc:
            raise UnsafeUrlError("invalid_url", str(exc)) from exc

        scheme = parsed.scheme.lower()

        if scheme not in ALLOWED_SCHEMES:
            raise UnsafeUrlError(
                "unsupported_scheme",
                f"Scheme {scheme or '(none)'!r} is not allowed.",
            )

        if parsed.username is not None or parsed.password is not None:
            raise UnsafeUrlError(
                "credentials_in_url",
                "URLs with embedded credentials are not allowed.",
            )

        if not parsed.hostname:
            raise UnsafeUrlError("missing_host", "URL has no hostname.")

        if parsed.fragment:
            # Fragments are never sent on the wire; dropping them keeps the
            # pinned URL unambiguous.
            parsed = parsed._replace(fragment="")

        host = _normalize_host(parsed.hostname)

        if host in _BLOCKED_HOSTNAMES or host.endswith(".localhost"):
            raise UnsafeUrlError("blocked_host", "Hostname is not routable publicly.")

        try:
            port = parsed.port
        except ValueError as exc:
            raise UnsafeUrlError("invalid_port", "URL port is invalid.") from exc

        default_port = 443 if scheme == "https" else 80
        port = default_port if port is None else port

        if port not in self.allowed_ports:
            raise UnsafeUrlError(
                "blocked_port",
                f"Port {port} is not allowed for outbound fetches.",
            )

        if _is_ip_literal(host):
            addresses = [host]
            hostname = host
        else:
            if _looks_like_obfuscated_ip(host):
                raise UnsafeUrlError(
                    "ambiguous_host",
                    "Numeric host encodings are not allowed.",
                )

            try:
                hostname = host.encode("idna").decode("ascii")
            except UnicodeError as exc:
                raise UnsafeUrlError(
                    "invalid_host",
                    "Hostname is not valid IDNA.",
                ) from exc

            try:
                addresses = await self._resolve(hostname, port)
            except OSError as exc:
                raise UnsafeUrlError(
                    "dns_resolution_failed",
                    "Hostname could not be resolved.",
                ) from exc

            if not addresses:
                raise UnsafeUrlError(
                    "dns_resolution_failed",
                    "Hostname resolved to no addresses.",
                )

        self._validate_addresses(addresses)

        pinned_ip = self._select_address(addresses)

        pinned_netloc = (
            f"[{pinned_ip}]" if ":" in pinned_ip else pinned_ip
        )
        if port != default_port:
            pinned_netloc = f"{pinned_netloc}:{port}"

        pinned_url = urlunsplit(
            (
                scheme,
                pinned_netloc,
                parsed.path or "/",
                parsed.query,
                "",
            )
        )

        sni_hostname = (
            hostname if scheme == "https" and not _is_ip_literal(host) else None
        )

        extensions = (
            {"sni_hostname": sni_hostname} if sni_hostname is not None else {}
        )

        return PinnedRequest(
            url=pinned_url,
            host_header=_format_host_header(hostname, port, default_port),
            sni_hostname=sni_hostname,
            scheme=scheme,
            host=hostname,
            port=port,
            ip_address=pinned_ip,
            extensions=extensions,
        )

    async def _resolve(self, host: str, port: int) -> list[str]:
        return list(await self._resolver(host, port))

    def _validate_addresses(self, addresses: Sequence[str]) -> None:
        if self.allow_private_networks:
            for address in addresses:
                try:
                    ipaddress.ip_address(address)
                except ValueError as exc:
                    raise UnsafeUrlError(
                        "invalid_host",
                        "Resolver returned a malformed address.",
                    ) from exc
            return

        for address in addresses:
            if is_blocked_address(address):
                raise UnsafeUrlError(
                    "blocked_address",
                    "URL resolves to a non-public network address.",
                )

    @staticmethod
    def _select_address(addresses: Sequence[str]) -> str:
        for address in addresses:
            if isinstance(ipaddress.ip_address(address), ipaddress.IPv4Address):
                return address
        return addresses[0]
