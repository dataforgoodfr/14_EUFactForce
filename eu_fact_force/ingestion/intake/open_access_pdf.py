"""Download one open-access PDF from the URL the listing provides.

The URL comes from third-party data, so only public https addresses are fetched
(redirects included) and the body is capped.
"""

import ipaddress
import logging
import socket
from pathlib import Path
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


def download_open_access_pdf(url: str, output_path: Path, *, session=None) -> bool:
    """Write the PDF at ``url`` and return True; False when refused, too big or not a PDF."""
    try:
        for _ in range(MAX_REDIRECTS + 1):
            if not _is_public_https(url):
                logger.warning("Refusing to fetch a PDF from %s: not a public https address.", url)
                return False
            response = (session or requests).get(url, timeout=TIMEOUT, stream=True, allow_redirects=False)
            status = response.status_code
            if status not in (301, 302, 303, 307, 308):
                break
            url = urljoin(url, response.headers["Location"])
        else:
            return False

        raise_if_unavailable(url, status)
        if status >= 400:
            return False
        body = bytearray()
        for piece in response.iter_content(65536):
            body += piece
            if len(body) > MAX_BYTES:
                logger.warning("PDF at %s is over %s bytes; skipped.", url, MAX_BYTES)
                return False
    except NETWORK_ERRORS as exc:
        raise SourceUnavailableError(f"{url} unreachable: {exc}") from exc

    if not body.startswith(b"%PDF"):
        return False
    output_path.write_bytes(body)
    return True
