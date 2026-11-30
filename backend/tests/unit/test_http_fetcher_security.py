"""Security tests for the outgoing HTTP fetcher."""

from __future__ import annotations

import gzip
import ssl
import zlib

import certifi
import httpx
import pytest

from app.tools.http_fetcher import (
    HttpSourceFetcher,
    _BodyDecoder,
    build_ssl_context,
)
from app.tools.source_failures import classify_source_failure
from app.tools.url_guard import (
    ResponseDecodingError,
    ResponseTooLargeError,
    TooManyRedirectsError,
    UnsafeUrlError,
    UnsupportedContentEncodingError,
    UnsupportedContentTypeError,
    UrlGuard,
)

PUBLIC_IP = "93.184.216.34"
METADATA_URL = "http://169.254.169.254/latest/meta-data/"


def _resolver_for(ip: str = PUBLIC_IP):
    async def resolver(_host: str, _port: int) -> list[str]:
        return [ip]

    return resolver


def _guard(resolver=None, **kwargs) -> UrlGuard:
    return UrlGuard(resolver=resolver or _resolver_for(), **kwargs)


class _StreamingTransport(httpx.AsyncBaseTransport):
    """Return responses without pre-reading the body.

    ``httpx.MockTransport`` reads the body eagerly, which applies content
    decoding before the fetcher can budget it. This transport preserves the
    raw wire bytes, matching a real network transport.
    """

    def __init__(self, handler) -> None:
        self._handler = handler

    async def handle_async_request(
        self,
        request: httpx.Request,
    ) -> httpx.Response:
        response = self._handler(request)

        if not response.is_stream_consumed:
            return response

        # Rebuild an eagerly-read response as a stream so the fetcher can
        # read the raw wire bytes exactly as a real transport delivers them.
        return httpx.Response(
            response.status_code,
            headers=response.headers,
            stream=httpx.ByteStream(response.content),
            request=request,
        )


def _transport(handler) -> httpx.AsyncBaseTransport:
    return _StreamingTransport(handler)


@pytest.mark.asyncio
async def test_fetch_pins_address_and_preserves_tls_hostname() -> None:
    """The request must target the vetted IP while keeping the real hostname."""

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            content=b"<p>Evidence</p>",
        )

    client = httpx.AsyncClient(transport=_transport(handler))
    fetcher = HttpSourceFetcher(client=client, guard=_guard())

    text = await fetcher.fetch("https://example.com/report?q=ai")

    assert text == "<p>Evidence</p>"
    request = seen[0]
    assert request.url.host == PUBLIC_IP
    assert request.url.path == "/report"
    assert request.url.query == b"q=ai"
    assert request.headers["host"] == "example.com"
    assert request.extensions["sni_hostname"] == "example.com"


@pytest.mark.asyncio
async def test_fetch_blocks_private_literal_before_any_request() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, content=b"secret")

    client = httpx.AsyncClient(transport=_transport(handler))
    fetcher = HttpSourceFetcher(client=client, guard=_guard())

    with pytest.raises(UnsafeUrlError) as exc_info:
        await fetcher.fetch("http://127.0.0.1/admin")

    assert exc_info.value.reason == "blocked_address"
    assert calls == 0


@pytest.mark.asyncio
async def test_every_redirect_hop_is_validated() -> None:
    """A public URL redirecting to cloud metadata must be refused."""

    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.path)
        return httpx.Response(
            302,
            headers={"location": METADATA_URL},
        )

    client = httpx.AsyncClient(transport=_transport(handler))
    fetcher = HttpSourceFetcher(client=client, guard=_guard())

    with pytest.raises(UnsafeUrlError) as exc_info:
        await fetcher.fetch("https://example.com/start")

    assert exc_info.value.reason == "blocked_address"
    assert requested == ["/start"]


@pytest.mark.asyncio
async def test_relative_redirect_revalidates_original_hostname() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)

        if request.url.path == "/start":
            return httpx.Response(302, headers={"location": "/final"})

        return httpx.Response(
            200,
            headers={"content-type": "text/plain"},
            content=b"final content",
        )

    client = httpx.AsyncClient(transport=_transport(handler))
    fetcher = HttpSourceFetcher(client=client, guard=_guard())

    text = await fetcher.fetch("https://example.com/start")

    assert text == "final content"
    assert len(seen) == 2
    assert all(request.url.host == PUBLIC_IP for request in seen)
    assert all(request.headers["host"] == "example.com" for request in seen)
    assert seen[1].url.path == "/final"


@pytest.mark.asyncio
async def test_redirect_chain_limit_enforced() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "/loop"})

    client = httpx.AsyncClient(transport=_transport(handler))
    fetcher = HttpSourceFetcher(
        client=client,
        guard=_guard(),
        max_redirects=2,
    )

    with pytest.raises(TooManyRedirectsError) as exc_info:
        await fetcher.fetch("https://example.com/loop")

    assert exc_info.value.reason == "too_many_redirects"


@pytest.mark.asyncio
async def test_redirect_without_location_is_rejected() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(302)

    client = httpx.AsyncClient(transport=_transport(handler))
    fetcher = HttpSourceFetcher(client=client, guard=_guard())

    with pytest.raises(UnsafeUrlError) as exc_info:
        await fetcher.fetch("https://example.com/start")

    assert exc_info.value.reason == "invalid_redirect"


@pytest.mark.asyncio
async def test_malformed_redirect_target_is_rejected() -> None:
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(302, headers={"location": "http://[broken"})

    client = httpx.AsyncClient(transport=_transport(handler))
    fetcher = HttpSourceFetcher(client=client, guard=_guard())

    with pytest.raises(UnsafeUrlError) as exc_info:
        await fetcher.fetch("https://example.com/start")

    # The malformed target is rejected by redirect parsing or by the guard;
    # either way it must never reach the network.
    assert exc_info.value.reason in {
        "invalid_redirect",
        "invalid_url",
        "invalid_host",
        "missing_host",
    }
    assert calls == 1


@pytest.mark.asyncio
async def test_declared_content_length_over_limit_is_rejected() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={
                "content-type": "text/plain",
                "content-length": "2000000",
            },
            content=b"small",
        )

    client = httpx.AsyncClient(transport=_transport(handler))
    fetcher = HttpSourceFetcher(
        client=client,
        guard=_guard(),
        max_response_bytes=1000,
    )

    with pytest.raises(ResponseTooLargeError):
        await fetcher.fetch("https://example.com/big")


@pytest.mark.asyncio
async def test_streamed_body_over_limit_is_rejected_without_length() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/plain"},
            content=b"x" * 5000,
        )

    client = httpx.AsyncClient(transport=_transport(handler))
    fetcher = HttpSourceFetcher(
        client=client,
        guard=_guard(),
        max_response_bytes=1000,
    )

    with pytest.raises(ResponseTooLargeError):
        await fetcher.fetch("https://example.com/stream")


@pytest.mark.asyncio
async def test_decompressed_size_limit_stops_gzip_bomb() -> None:
    compressed = gzip.compress(b"a" * 500_000)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={
                "content-type": "text/plain",
                "content-encoding": "gzip",
            },
            stream=httpx.ByteStream(compressed),
        )

    client = httpx.AsyncClient(transport=_transport(handler))
    fetcher = HttpSourceFetcher(
        client=client,
        guard=_guard(),
        max_response_bytes=10_000,
    )

    with pytest.raises(ResponseTooLargeError):
        await fetcher.fetch("https://example.com/bomb")


@pytest.mark.asyncio
async def test_body_within_limit_is_decoded_with_declared_charset() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=iso-8859-1"},
            content="café".encode("iso-8859-1"),
        )

    client = httpx.AsyncClient(transport=_transport(handler))
    fetcher = HttpSourceFetcher(client=client, guard=_guard())

    assert await fetcher.fetch("https://example.com/cafe") == "café"


@pytest.mark.parametrize(
    "content_type",
    ["application/pdf", "image/png", "video/mp4", "application/octet-stream"],
)
@pytest.mark.asyncio
async def test_binary_content_types_are_rejected(content_type: str) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": content_type},
            content=b"\x00\x01\x02",
        )

    client = httpx.AsyncClient(transport=_transport(handler))
    fetcher = HttpSourceFetcher(client=client, guard=_guard())

    with pytest.raises(UnsupportedContentTypeError):
        await fetcher.fetch("https://example.com/binary")


@pytest.mark.asyncio
async def test_missing_content_type_is_allowed() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"plain text")

    client = httpx.AsyncClient(transport=_transport(handler))
    fetcher = HttpSourceFetcher(client=client, guard=_guard())

    assert await fetcher.fetch("https://example.com/no-type") == "plain text"


@pytest.mark.asyncio
async def test_private_network_opt_in_allows_loopback() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "127.0.0.1"
        return httpx.Response(
            200,
            headers={"content-type": "text/plain"},
            content=b"local",
        )

    client = httpx.AsyncClient(transport=_transport(handler))
    fetcher = HttpSourceFetcher(
        client=client,
        guard=UrlGuard(
            allow_private_networks=True,
            allowed_ports={80, 443, 8000},
        ),
    )

    assert await fetcher.fetch("http://127.0.0.1:8000/health") == "local"


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (UnsafeUrlError("blocked_address", "detail"), "blocked_address"),
        (UnsafeUrlError("blocked_host", "detail"), "blocked_host"),
        (UnsafeUrlError("ambiguous_host", "detail"), "ambiguous_host"),
        (ResponseTooLargeError(), "response_too_large"),
        (UnsupportedContentTypeError(), "unsupported_content_type"),
        (TooManyRedirectsError(), "too_many_redirects"),
    ],
)
def test_security_failures_are_not_retryable(
    error: Exception,
    reason: str,
) -> None:
    error_type, message, retryable = classify_source_failure("fetch", error)

    assert error_type == reason
    assert retryable is False
    assert "detail" not in message


# ── Transport hardening ────────────────────────────────────────────────


def test_client_options_ignore_ambient_environment() -> None:
    """Proxy and CA overrides from the host environment must not be used."""

    fetcher = HttpSourceFetcher(guard=_guard())
    options = fetcher._client_options()

    assert options["trust_env"] is False
    assert options["verify"] is fetcher.ssl_context
    assert fetcher.ssl_context.check_hostname is True
    assert fetcher.ssl_context.verify_mode == ssl.CERT_REQUIRED
    assert fetcher.ssl_context.minimum_version >= ssl.TLSVersion.TLSv1_2


@pytest.mark.asyncio
async def test_proxy_environment_is_ignored_and_reported(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Ignoring proxy variables must be observable, never silent."""

    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:3128")
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:3128")

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            headers={"content-type": "text/plain"},
            content=b"ok",
        )

    client = httpx.AsyncClient(
        transport=_transport(handler),
        trust_env=False,
    )
    fetcher = HttpSourceFetcher(client=client, guard=_guard())

    with caplog.at_level("WARNING"):
        assert await fetcher.fetch("https://example.com/report") == "ok"

    # The request went straight to the pinned address, not through a proxy.
    assert seen[0].url.host == PUBLIC_IP
    assert "proxy_environment_ignored" in caplog.text


def test_ssl_cert_file_cannot_replace_ca_store(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    """An ambient SSL_CERT_FILE must not shrink the trust store."""

    empty_bundle = tmp_path / "empty.pem"
    empty_bundle.write_text("", encoding="utf-8")

    monkeypatch.setenv("SSL_CERT_FILE", str(empty_bundle))
    monkeypatch.setenv("SSL_CERT_DIR", str(tmp_path))

    context = build_ssl_context()
    baseline = build_ssl_context(ca_bundle=certifi.where())

    assert len(context.get_ca_certs()) == len(baseline.get_ca_certs())
    assert len(context.get_ca_certs()) > 50


# ── Bounded decompression ──────────────────────────────────────────────


def test_single_chunk_gzip_bomb_stays_within_the_budget() -> None:
    """One compressed chunk must not expand into an unbounded buffer."""

    compressed = gzip.compress(b"\0" * 30_000_000)
    fetcher = HttpSourceFetcher(guard=_guard(), max_response_bytes=1024)
    decoder = _BodyDecoder("gzip")
    buffer = bytearray()

    with pytest.raises(ResponseTooLargeError):
        fetcher._extend_decompressed(buffer, decoder, compressed)

    assert len(buffer) <= fetcher.max_response_bytes + 1


@pytest.mark.asyncio
async def test_gzip_bomb_delivered_as_one_chunk_is_rejected() -> None:
    compressed = gzip.compress(b"\0" * 30_000_000)

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={
                "content-type": "text/plain",
                "content-encoding": "gzip",
            },
            stream=httpx.ByteStream(compressed),
        )

    client = httpx.AsyncClient(
        transport=_transport(handler),
        trust_env=False,
    )
    fetcher = HttpSourceFetcher(
        client=client,
        guard=_guard(),
        max_response_bytes=10_000,
    )

    with pytest.raises(ResponseTooLargeError):
        await fetcher.fetch("https://example.com/bomb")


@pytest.mark.parametrize(
    "body",
    [
        zlib.compress(b"\0" * 30_000_000),
        zlib.compress(b"\0" * 30_000_000)[2:-4],
    ],
    ids=["zlib-wrapped", "raw-deflate"],
)
def test_single_chunk_deflate_bomb_stays_within_the_budget(
    body: bytes,
) -> None:
    """The deflate decoder must be bounded for both wrapper forms."""

    fetcher = HttpSourceFetcher(guard=_guard(), max_response_bytes=1024)
    decoder = _BodyDecoder("deflate")
    buffer = bytearray()

    with pytest.raises(ResponseTooLargeError):
        fetcher._extend_decompressed(buffer, decoder, body)

    assert len(buffer) <= fetcher.max_response_bytes + 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        zlib.compress(b"\0" * 30_000_000),
        zlib.compress(b"\0" * 30_000_000)[2:-4],
    ],
    ids=["zlib-wrapped", "raw-deflate"],
)
async def test_deflate_bomb_is_rejected_after_bounded_decoding(
    body: bytes,
) -> None:
    """A deflate bomb must be refused even though its wire size is small."""

    budget = 100_000

    # The compressed payload fits the budget; only the decoded size exceeds
    # it, so the rejection must come from the decompression limit.
    assert len(body) < budget

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={
                "content-type": "text/plain",
                "content-encoding": "deflate",
            },
            stream=httpx.ByteStream(body),
        )

    client = httpx.AsyncClient(
        transport=_transport(handler),
        trust_env=False,
    )
    fetcher = HttpSourceFetcher(
        client=client,
        guard=_guard(),
        max_response_bytes=budget,
    )

    with pytest.raises(ResponseTooLargeError):
        await fetcher.fetch("https://example.com/deflate-bomb")


@pytest.mark.asyncio
async def test_x_gzip_body_within_budget_is_decoded() -> None:
    payload = ("Quarterly output rose. " * 50).encode("utf-8")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={
                "content-type": "text/plain; charset=utf-8",
                "content-encoding": "x-gzip",
            },
            stream=httpx.ByteStream(gzip.compress(payload)),
        )

    client = httpx.AsyncClient(
        transport=_transport(handler),
        trust_env=False,
    )
    fetcher = HttpSourceFetcher(client=client, guard=_guard())

    assert await fetcher.fetch("https://example.com/x-gzip") == payload.decode()


@pytest.mark.asyncio
async def test_identity_encoding_passes_the_body_through() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={
                "content-type": "text/plain",
                "content-encoding": "identity",
            },
            content=b"uncompressed body",
        )

    client = httpx.AsyncClient(
        transport=_transport(handler),
        trust_env=False,
    )
    fetcher = HttpSourceFetcher(client=client, guard=_guard())

    assert await fetcher.fetch("https://example.com/identity") == (
        "uncompressed body"
    )


@pytest.mark.asyncio
async def test_gzip_body_within_budget_is_decoded() -> None:
    payload = ("Routine task demand fell. " * 20).encode("utf-8")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={
                "content-type": "text/plain; charset=utf-8",
                "content-encoding": "gzip",
            },
            stream=httpx.ByteStream(gzip.compress(payload)),
        )

    client = httpx.AsyncClient(
        transport=_transport(handler),
        trust_env=False,
    )
    fetcher = HttpSourceFetcher(client=client, guard=_guard())

    assert await fetcher.fetch("https://example.com/gzip") == payload.decode()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        zlib.compress(b"deflate with zlib wrapper"),
        zlib.compress(b"raw deflate body")[2:-4],
    ],
    ids=["zlib-wrapped", "raw-deflate"],
)
async def test_deflate_bodies_are_decoded(body: bytes) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={
                "content-type": "text/plain",
                "content-encoding": "deflate",
            },
            stream=httpx.ByteStream(body),
        )

    client = httpx.AsyncClient(
        transport=_transport(handler),
        trust_env=False,
    )
    fetcher = HttpSourceFetcher(client=client, guard=_guard())

    result = await fetcher.fetch("https://example.com/deflate")

    assert "deflate" in result


@pytest.mark.asyncio
@pytest.mark.parametrize("encoding", ["br", "zstd", "gzip, deflate"])
async def test_unsupported_content_encodings_are_rejected(
    encoding: str,
) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={
                "content-type": "text/plain",
                "content-encoding": encoding,
            },
            stream=httpx.ByteStream(b"encoded"),
        )

    client = httpx.AsyncClient(
        transport=_transport(handler),
        trust_env=False,
    )
    fetcher = HttpSourceFetcher(client=client, guard=_guard())

    with pytest.raises(UnsupportedContentEncodingError) as exc_info:
        await fetcher.fetch("https://example.com/encoded")

    assert exc_info.value.reason == "unsupported_content_encoding"


@pytest.mark.asyncio
async def test_corrupt_gzip_body_is_reported_as_decoding_error() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={
                "content-type": "text/plain",
                "content-encoding": "gzip",
            },
            stream=httpx.ByteStream(b"not a gzip stream"),
        )

    client = httpx.AsyncClient(
        transport=_transport(handler),
        trust_env=False,
    )
    fetcher = HttpSourceFetcher(client=client, guard=_guard())

    with pytest.raises(ResponseDecodingError) as exc_info:
        await fetcher.fetch("https://example.com/corrupt")

    assert exc_info.value.reason == "invalid_response_encoding"


@pytest.mark.asyncio
async def test_compressed_payload_over_budget_is_rejected() -> None:
    """The compressed input is budgeted too, not only the decoded output."""

    incompressible = bytes(range(256)) * 200

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={
                "content-type": "text/plain",
                "content-encoding": "gzip",
            },
            stream=httpx.ByteStream(gzip.compress(incompressible)),
        )

    client = httpx.AsyncClient(
        transport=_transport(handler),
        trust_env=False,
    )
    fetcher = HttpSourceFetcher(
        client=client,
        guard=_guard(),
        max_response_bytes=1024,
    )

    with pytest.raises(ResponseTooLargeError):
        await fetcher.fetch("https://example.com/large-compressed")
