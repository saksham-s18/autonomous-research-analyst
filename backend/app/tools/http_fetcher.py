"""HTTP source fetcher with SSRF protection and bounded responses."""

from __future__ import annotations

import logging
import os
import ssl
import zlib
from contextlib import nullcontext

import certifi
import httpx

from app.core.config import settings
from app.tools.fetch import SourceFetcher
from app.tools.url_guard import (
    PinnedRequest,
    ResponseDecodingError,
    ResponseTooLargeError,
    TooManyRedirectsError,
    UnsafeUrlError,
    UnsupportedContentEncodingError,
    UnsupportedContentTypeError,
    UrlGuard,
)

logger = logging.getLogger(__name__)

REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})

DEFAULT_ALLOWED_CONTENT_TYPES = frozenset(
    {
        "text/html",
        "application/xhtml+xml",
        "text/plain",
        "text/markdown",
        "application/json",
        "application/xml",
        "text/xml",
        "application/rss+xml",
        "application/atom+xml",
    }
)

# Ambient proxy configuration is never trusted for outbound fetches: a proxy
# chosen by the host environment would terminate TLS with its own certificate
# for the pinned address, silently voiding the guard's hostname verification.
# Operators who need a proxy must configure one explicitly, which this client
# intentionally does not support.
_PROXY_ENVIRONMENT_VARIABLES = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
)

_GZIP_ENCODINGS = frozenset({"gzip", "x-gzip"})


def build_ssl_context(ca_bundle: str | None = None) -> ssl.SSLContext:
    """Return the explicit TLS context used for outbound fetches.

    The trust store is loaded from an explicit CA bundle (``certifi`` by
    default) instead of the ambient environment, so ``SSL_CERT_FILE`` and
    ``SSL_CERT_DIR`` cannot silently replace it with a smaller or attacker
    supplied store. Hostname verification and certificate validation are
    always on.
    """

    context = ssl.create_default_context(cafile=ca_bundle or certifi.where())
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    return context


def configured_proxy_environment() -> list[str]:
    """Return the ambient proxy variables that will be ignored, if any."""

    return [
        name
        for name in _PROXY_ENVIRONMENT_VARIABLES
        if os.environ.get(name)
    ]


def _has_zlib_header(prefix: bytes) -> bool:
    """Return whether ``prefix`` starts with a zlib (RFC 1950) header."""

    if len(prefix) < 2:
        return False

    cmf, flg = prefix[0], prefix[1]

    return (cmf & 0x0F) == 8 and ((cmf << 8) | flg) % 31 == 0


class _BodyDecoder:
    """Incrementally decode one response content encoding with a hard cap.

    Decompression is performed with an explicit output limit so a small
    compressed payload cannot be expanded into an unbounded buffer before the
    budget check runs.
    """

    def __init__(self, encoding: str) -> None:
        self.encoding = encoding
        self._deflate_header_checked = False

        if encoding in ("", "identity"):
            self._object: zlib._Decompress | None = None
        elif encoding in _GZIP_ENCODINGS:
            self._object = zlib.decompressobj(16 + zlib.MAX_WBITS)
        elif encoding == "deflate":
            self._object = zlib.decompressobj(zlib.MAX_WBITS)
        else:
            raise UnsupportedContentEncodingError(
                f"Content encoding {encoding!r} is not supported.",
            )

    @property
    def is_identity(self) -> bool:
        return self._object is None

    def decompress(self, data: bytes, max_length: int) -> bytes:
        if self._object is None:
            return data

        if self.encoding == "deflate" and not self._deflate_header_checked:
            self._deflate_header_checked = True

            if len(data) >= 2 and not _has_zlib_header(data[:2]):
                # Some servers send raw DEFLATE (RFC 1951) without the zlib
                # wrapper; auto-detection needs an explicit raw window.
                self._object = zlib.decompressobj(-zlib.MAX_WBITS)

        return self._object.decompress(data, max_length)

    @property
    def unconsumed_tail(self) -> bytes:
        if self._object is None:
            return b""

        return self._object.unconsumed_tail

    def flush(self) -> bytes:
        if self._object is None:
            return b""

        return self._object.flush()


class HttpSourceFetcher(SourceFetcher):
    """Fetch source pages over HTTP without exposing internal networks.

    Redirects are followed manually so that every hop is validated and pinned
    independently, and each hop uses its own connection so a TLS session
    authenticated for one hostname can never be reused for another. Response
    bodies are decoded incrementally against the configured byte budget, so a
    small compressed payload cannot expand past the limit.

    Ambient environment configuration is deliberately ignored: proxies and CA
    overrides from ``HTTP_PROXY``/``HTTPS_PROXY``/``ALL_PROXY`` and
    ``SSL_CERT_FILE``/``SSL_CERT_DIR`` are not honored, because either would
    defeat the pinned-address TLS model.
    """

    def __init__(
        self,
        timeout: float | None = None,
        client: httpx.AsyncClient | None = None,
        guard: UrlGuard | None = None,
        max_redirects: int | None = None,
        max_response_bytes: int | None = None,
        allowed_content_types: frozenset[str] | None = None,
        user_agent: str = "AutonomousResearchAnalyst/1.0",
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        self.timeout = (
            timeout if timeout is not None else settings.fetch_timeout_seconds
        )
        self._client = client
        self.guard = guard or UrlGuard(
            allowed_ports=settings.fetch_allowed_ports_set,
            allow_private_networks=settings.fetch_allow_private_networks,
        )
        self.max_redirects = (
            max_redirects
            if max_redirects is not None
            else settings.fetch_max_redirects
        )
        self.max_response_bytes = (
            max_response_bytes
            if max_response_bytes is not None
            else settings.fetch_max_response_bytes
        )
        self.allowed_content_types = (
            allowed_content_types
            if allowed_content_types is not None
            else _configured_content_types()
        )
        self.user_agent = user_agent
        self.ssl_context = ssl_context or build_ssl_context()

    def _client_options(self) -> dict[str, object]:
        """Return hardened options for an outbound client."""

        return {
            "timeout": self.timeout,
            "follow_redirects": False,
            # Ignore proxy and CA settings from the host environment.
            "trust_env": False,
            "verify": self.ssl_context,
            # A single request per hop, with no keep-alive, so a pooled TLS
            # connection cannot be reused after a hostname change.
            "limits": httpx.Limits(
                max_connections=1,
                max_keepalive_connections=0,
            ),
        }

    def _new_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(**self._client_options())  # type: ignore[arg-type]

    def _hop_client(self) -> object:
        """Yield a client for exactly one redirect hop.

        An injected client is reused as-is (its pooling is the caller's
        responsibility, which only happens in tests); the production path
        creates a fresh client per hop.
        """

        if self._client is not None:
            return nullcontext(self._client)

        return self._new_client()

    async def fetch(self, url: str) -> str:
        """Fetch page content, validating every redirect hop."""

        ignored_proxy_variables = configured_proxy_environment()

        if ignored_proxy_variables:
            logger.warning(
                "proxy_environment_ignored",
                extra={"variables": ignored_proxy_variables},
            )

        current_url = url

        for _hop in range(self.max_redirects + 1):
            pinned = await self.guard.prepare(current_url)

            async with self._hop_client() as client:  # type: ignore[union-attr]
                redirect, body = await self._request_hop(client, pinned)

            if redirect is not None:
                current_url = self._redirect_target(current_url, redirect)
                continue

            return body or ""

        raise TooManyRedirectsError(
            f"Exceeded {self.max_redirects} redirects while fetching source.",
        )

    async def _request_hop(
        self,
        client: httpx.AsyncClient,
        pinned: PinnedRequest,
    ) -> tuple[str | None, str | None]:
        async with client.stream(
            "GET",
            pinned.url,
            headers=self._headers(pinned),
            follow_redirects=False,
            timeout=self.timeout,
            extensions=pinned.extensions or None,
        ) as response:
            if response.status_code in REDIRECT_STATUS_CODES:
                location = response.headers.get("location")

                if not location:
                    raise UnsafeUrlError(
                        "invalid_redirect",
                        "Redirect response has no Location header.",
                    )

                return location, None

            response.raise_for_status()

            self._check_content_type(response)
            body = await self._read_limited(response)

            return None, body.decode(
                response.charset_encoding or "utf-8",
                errors="replace",
            )

    @staticmethod
    def _redirect_target(current_url: str, location: str) -> str:
        # Join against the logical URL so the redirect target is validated as
        # written, never against the pinned address.
        try:
            return str(httpx.URL(current_url).join(location))
        except (httpx.InvalidURL, ValueError) as exc:
            raise UnsafeUrlError(
                "invalid_redirect",
                "Redirect target is not a valid URL.",
            ) from exc

    def _headers(self, pinned: PinnedRequest) -> dict[str, str]:
        headers = {
            "User-Agent": self.user_agent,
            "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5",
            "Host": pinned.host_header,
            "Connection": "close",
        }

        if pinned.scheme == "https":
            headers["Accept-Encoding"] = "gzip, deflate"

        return headers

    def _check_content_type(self, response: httpx.Response) -> None:
        raw_content_type = response.headers.get("content-type")

        if not raw_content_type:
            return

        content_type = raw_content_type.split(";", 1)[0].strip().lower()

        if content_type and content_type not in self.allowed_content_types:
            raise UnsupportedContentTypeError(
                f"Content type {content_type!r} is not fetchable text.",
            )

    async def _read_limited(self, response: httpx.Response) -> bytes:
        self._check_declared_length(response)

        decoder = _BodyDecoder(_response_encoding(response))
        buffer = bytearray()
        raw_bytes = 0

        try:
            async for chunk in response.aiter_raw():
                raw_bytes += len(chunk)

                if raw_bytes > self.max_response_bytes:
                    raise ResponseTooLargeError(
                        "Compressed response exceeds the size limit.",
                    )

                self._extend_decompressed(buffer, decoder, chunk)

            self._extend_from_flush(buffer, decoder)
        except zlib.error as exc:
            raise ResponseDecodingError(
                "Response body could not be decompressed.",
            ) from exc

        # Secondary safeguard: account for the decoded body after the loop as
        # well, in case a decoder produced output without an exact limit.
        if len(buffer) > self.max_response_bytes:
            raise ResponseTooLargeError(
                "Decompressed response exceeds the size limit.",
            )

        return bytes(buffer)

    def _check_declared_length(self, response: httpx.Response) -> None:
        declared_length = response.headers.get("content-length")

        if declared_length is None:
            return

        try:
            declared_bytes = int(declared_length)
        except ValueError:
            return

        if declared_bytes > self.max_response_bytes:
            raise ResponseTooLargeError(
                "Declared Content-Length exceeds the response size limit.",
            )

    def _extend_decompressed(
        self,
        buffer: bytearray,
        decoder: _BodyDecoder,
        chunk: bytes,
    ) -> None:
        data = chunk

        while True:
            # Always allow at least one more byte so an over-budget body is
            # detected instead of being silently truncated to the limit.
            remaining = self.max_response_bytes + 1 - len(buffer)
            buffer.extend(decoder.decompress(data, remaining))

            if len(buffer) > self.max_response_bytes:
                raise ResponseTooLargeError(
                    "Decompressed response exceeds the size limit.",
                )

            data = decoder.unconsumed_tail

            if not data:
                return

    def _extend_from_flush(
        self,
        buffer: bytearray,
        decoder: _BodyDecoder,
    ) -> None:
        buffer.extend(decoder.flush())

        if len(buffer) > self.max_response_bytes:
            raise ResponseTooLargeError(
                "Decompressed response exceeds the size limit.",
            )


def _response_encoding(response: httpx.Response) -> str:
    raw_encoding = response.headers.get("content-encoding", "")
    encodings = [
        item.strip().lower()
        for item in raw_encoding.split(",")
        if item.strip()
    ]

    if not encodings:
        return "identity"

    if len(encodings) > 1:
        raise UnsupportedContentEncodingError(
            "Stacked content encodings are not supported.",
        )

    return encodings[0]


def _configured_content_types() -> frozenset[str]:
    configured = {
        item.strip().lower()
        for item in settings.fetch_allowed_content_types.split(",")
        if item.strip()
    }

    return frozenset(configured) if configured else DEFAULT_ALLOWED_CONTENT_TYPES
