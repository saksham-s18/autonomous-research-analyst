"""Network-level transport security tests for the outbound fetcher.

These tests run a real loopback TLS server with locally generated
certificates, so they exercise the actual socket, handshake, SNI, ``Host``
header and DNS-pinning behaviour instead of mocking the transport. No
external network access is required.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import ssl
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio

from app.tools.http_fetcher import HttpSourceFetcher, build_ssl_context
from app.tools.url_guard import UrlGuard

OPENSSL = shutil.which("openssl")

pytestmark = pytest.mark.skipif(
    OPENSSL is None,
    reason="openssl CLI is required to generate local test certificates",
)

HOST_A = "a.example.test"
HOST_B = "b.example.test"
HOST_MISMATCH = "mismatch.example.test"


def _openssl(*args: str) -> None:
    subprocess.run(
        [OPENSSL, *args],
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture(scope="module")
def certificates(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """Generate a throwaway CA and a server certificate for A and B."""

    root = tmp_path_factory.mktemp("tls")

    ca_key = root / "ca.key"
    ca_crt = root / "ca.crt"
    server_key = root / "server.key"
    server_csr = root / "server.csr"
    server_crt = root / "server.crt"
    config = root / "server.cnf"

    config.write_text(
        "\n".join(
            [
                "[req]",
                "distinguished_name = dn",
                "prompt = no",
                "",
                "[dn]",
                "CN = a.example.test",
                "",
                "[v3_req]",
                f"subjectAltName = DNS:{HOST_A}, DNS:{HOST_B}",
                "basicConstraints = CA:FALSE",
                "keyUsage = digitalSignature, keyEncipherment",
                "extendedKeyUsage = serverAuth",
            ]
        ),
        encoding="utf-8",
    )

    _openssl(
        "req",
        "-x509",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-keyout",
        str(ca_key),
        "-out",
        str(ca_crt),
        "-days",
        "2",
        "-subj",
        "/CN=Test Research Analyst CA",
        "-addext",
        "basicConstraints=critical,CA:TRUE",
    )
    _openssl(
        "req",
        "-new",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-keyout",
        str(server_key),
        "-out",
        str(server_csr),
        "-config",
        str(config),
    )
    _openssl(
        "x509",
        "-req",
        "-in",
        str(server_csr),
        "-CA",
        str(ca_crt),
        "-CAkey",
        str(ca_key),
        "-CAcreateserial",
        "-out",
        str(server_crt),
        "-days",
        "2",
        "-extfile",
        str(config),
        "-extensions",
        "v3_req",
    )

    return {
        "ca_crt": ca_crt,
        "server_key": server_key,
        "server_crt": server_crt,
    }


class _TlsServer:
    """Minimal HTTPS server that records TLS and HTTP-level observations."""

    def __init__(self, certificate: Path, key: Path) -> None:
        self.sni: list[str | None] = []
        self.hosts: list[str] = []
        self.paths: list[str] = []
        self.peers: list[str] = []
        self.port = 0
        self._server: asyncio.AbstractServer | None = None
        self._context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self._context.load_cert_chain(str(certificate), str(key))
        self._context.set_servername_callback(self._record_sni)

    def _record_sni(
        self,
        _socket: ssl.SSLSocket,
        server_name: str | None,
        _context: ssl.SSLContext,
    ) -> None:
        self.sni.append(server_name)

    async def start(self) -> None:
        self._server = await asyncio.start_server(
            self._handle,
            "127.0.0.1",
            0,
            ssl=self._context,
        )
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _handle(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        peer = writer.get_extra_info("peername")

        if peer:
            self.peers.append(str(peer[0]))

        try:
            request = await reader.readuntil(b"\r\n\r\n")
        except (asyncio.IncompleteReadError, ConnectionError):
            writer.close()
            return

        lines = request.decode("latin-1").split("\r\n")
        path = lines[0].split(" ")[1]
        host = ""

        for line in lines[1:]:
            if line.lower().startswith("host:"):
                host = line.split(":", 1)[1].strip()

        self.paths.append(path)
        self.hosts.append(host)

        if path.startswith("/redirect-to-b"):
            reader_line = (
                f"Location: https://{HOST_B}:{self.port}/final\r\n"
            ).encode("ascii")
            writer.write(
                b"HTTP/1.1 302 Found\r\n"
                + reader_line
                + b"Content-Length: 0\r\nConnection: close\r\n\r\n"
            )
        else:
            body = b"secure body"
            writer.write(
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: text/plain\r\n"
                + f"Content-Length: {len(body)}\r\n".encode("ascii")
                + b"Connection: close\r\n\r\n"
                + body
            )

        await writer.drain()
        writer.close()

        try:
            await writer.wait_closed()
        except ConnectionError:  # pragma: no cover - client already gone
            pass


@pytest_asyncio.fixture
async def tls_server(
    certificates: dict[str, Path],
) -> Any:
    server = _TlsServer(certificates["server_crt"], certificates["server_key"])
    await server.start()

    try:
        yield server
    finally:
        await server.stop()


def _guard(
    port: int,
    resolver,
) -> UrlGuard:
    return UrlGuard(
        allowed_ports={port},
        allow_private_networks=True,
        resolver=resolver,
    )


def _fetcher(server: _TlsServer, certificates: dict[str, Path], resolver):
    return HttpSourceFetcher(
        guard=_guard(server.port, resolver),
        ssl_context=build_ssl_context(str(certificates["ca_crt"])),
        timeout=10.0,
    )


def _single_answer(host: str) -> str:
    return "127.0.0.1" if host in {HOST_A, HOST_B, HOST_MISMATCH} else host


def _resolver_for(*, calls: list[str] | None = None):
    async def resolver(host: str, _port: int) -> list[str]:
        if calls is not None:
            calls.append(host)

        return [_single_answer(host)]

    return resolver


@pytest.mark.asyncio
async def test_valid_certificate_sni_and_host_header_are_preserved(
    tls_server: _TlsServer,
    certificates: dict[str, Path],
) -> None:
    """The pinned IP is contacted while Host and SNI keep the real hostname."""

    fetcher = _fetcher(tls_server, certificates, _resolver_for())

    body = await fetcher.fetch(f"https://{HOST_A}:{tls_server.port}/ok")

    assert body == "secure body"

    # Real socket connected to the pinned loopback address.
    assert tls_server.peers == ["127.0.0.1"]

    # TLS Server Name Indication carried the original hostname, so the
    # certificate was verified against it rather than against the IP.
    assert tls_server.sni == [HOST_A]

    # The HTTP Host header kept the original hostname (with the port).
    assert tls_server.hosts == [f"{HOST_A}:{tls_server.port}"]
    assert tls_server.paths == ["/ok"]


@pytest.mark.asyncio
async def test_certificate_for_a_different_hostname_is_rejected(
    tls_server: _TlsServer,
    certificates: dict[str, Path],
) -> None:
    """A certificate that does not cover the requested hostname must fail."""

    fetcher = _fetcher(tls_server, certificates, _resolver_for())

    with pytest.raises(httpx.ConnectError) as exc_info:
        await fetcher.fetch(f"https://{HOST_MISMATCH}:{tls_server.port}/ok")

    message = str(exc_info.value)

    assert "CERTIFICATE_VERIFY_FAILED" in message or "certificate" in message.lower()

    # The handshake failed, so no HTTP request was ever served.
    assert tls_server.paths == []


@pytest.mark.asyncio
async def test_proxy_environment_variables_are_not_used(
    tls_server: _TlsServer,
    certificates: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Ambient proxy configuration must not redirect the pinned request."""

    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")

    fetcher = _fetcher(tls_server, certificates, _resolver_for())

    with caplog.at_level(logging.WARNING):
        body = await fetcher.fetch(f"https://{HOST_A}:{tls_server.port}/ok")

    assert body == "secure body"
    assert tls_server.paths == ["/ok"]
    assert "proxy_environment_ignored" in caplog.text


@pytest.mark.asyncio
async def test_pinned_address_is_not_re_resolved_at_connect_time(
    tls_server: _TlsServer,
    certificates: dict[str, Path],
) -> None:
    """A DNS answer that flips after validation must not affect the socket.

    The resolver returns the vetted address once and a different address on
    any later call. Because the connection is pinned to the validated answer,
    only one lookup happens and the request still reaches the vetted host.
    """

    calls: list[str] = []
    answers = {"count": 0}

    async def rebinding_resolver(host: str, _port: int) -> list[str]:
        calls.append(host)
        answers["count"] += 1

        if answers["count"] == 1:
            return ["127.0.0.1"]

        return ["10.255.255.1"]

    fetcher = _fetcher(tls_server, certificates, rebinding_resolver)

    body = await fetcher.fetch(f"https://{HOST_A}:{tls_server.port}/ok")

    assert body == "secure body"
    assert calls == [HOST_A]
    assert tls_server.peers == ["127.0.0.1"]


@pytest.mark.asyncio
async def test_redirect_across_hostnames_uses_a_separate_tls_connection(
    tls_server: _TlsServer,
    certificates: dict[str, Path],
) -> None:
    """Each hop must perform its own handshake with its own hostname."""

    calls: list[str] = []
    fetcher = _fetcher(tls_server, certificates, _resolver_for(calls=calls))

    body = await fetcher.fetch(
        f"https://{HOST_A}:{tls_server.port}/redirect-to-b",
    )

    assert body == "secure body"

    # Two independent handshakes, each with the hostname of its own hop: a
    # connection authenticated for A was never reused for B.
    assert tls_server.sni == [HOST_A, HOST_B]
    assert tls_server.paths == ["/redirect-to-b", "/final"]
    assert tls_server.hosts == [
        f"{HOST_A}:{tls_server.port}",
        f"{HOST_B}:{tls_server.port}",
    ]
    assert calls == [HOST_A, HOST_B]
    assert tls_server.peers == ["127.0.0.1", "127.0.0.1"]
