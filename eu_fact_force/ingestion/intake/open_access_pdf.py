"""Fetch one PDF from a URL that comes from third-party data (OpenAlex, Unpaywall, a CSV).

The URL comes from outside, so only public https addresses are fetched
(redirects included) and the body is capped.
"""

import ipaddress
import logging
import socket
from urllib.parse import urljoin, urlsplit

import requests

from eu_fact_force.ingestion.intake.errors import NETWORK_ERRORS, SourceUnavailableError, raise_if_unavailable

TIMEOUT = 30
MAX_BYTES = 50 * 1024 * 1024
MAX_REDIRECTS = 5

logger = logging.getLogger(__name__)


def _is_public_https(url: str) -> bool:
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        return False
    try:
        addresses = socket.getaddrinfo(parts.hostname, parts.port or 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise SourceUnavailableError(f"{parts.hostname} does not resolve: {exc}") from exc
    # shortcut: requests resolves the name again, so DNS rebinding gets through; pin the IP if that matters
    return all(ipaddress.ip_address(a[4][0].split("%")[0]).is_global for a in addresses)


def fetch_public_pdf(url: str, *, session=None) -> bytes | None:
    """The PDF at ``url``, or None when refused, too big or not a PDF."""
    try:
        for _ in range(MAX_REDIRECTS + 1):
            if not _is_public_https(url):
                logger.warning("Refusing to fetch a PDF from %s: not a public https address.", url)
                return None
            response = (session or requests).get(url, timeout=TIMEOUT, stream=True, allow_redirects=False)
            status = response.status_code
            if status not in (301, 302, 303, 307, 308):
                break
            url = urljoin(url, response.headers["Location"])
        else:
            return None

        raise_if_unavailable(url, status)
        if status >= 400:
            return None
        body = bytearray()
        for piece in response.iter_content(65536):
            body += piece
            if len(body) > MAX_BYTES:
                logger.warning("PDF at %s is over %s bytes; skipped.", url, MAX_BYTES)
                return None
    except NETWORK_ERRORS as exc:
        raise SourceUnavailableError(f"{url} unreachable: {exc}") from exc

    return bytes(body) if body.startswith(b"%PDF") else None
