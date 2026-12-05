"""Download one open-access PDF from the exact URL the listing provides."""

from pathlib import Path

import requests

from eu_fact_force.ingestion.intake.errors import SourceUnavailableError, raise_if_unavailable

TIMEOUT = 30


def download_open_access_pdf(url: str, output_path: Path, *, session=None) -> bool:
    """Write the PDF at ``url`` and return True; False when refused or not a PDF."""
    try:
        response = (session or requests).get(url, timeout=TIMEOUT)
    except (requests.Timeout, requests.ConnectionError) as exc:
        raise SourceUnavailableError(f"{url} unreachable: {exc}") from exc

    status = response.status_code
    raise_if_unavailable(url, status)
    if status >= 400 or not response.content.startswith(b"%PDF"):
        return False
    output_path.write_bytes(response.content)
    return True
