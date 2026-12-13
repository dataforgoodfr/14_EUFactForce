"""NCBI E-utilities client for PubMed Central full text."""

import os
import time

import requests

from eu_fact_force.ingestion.intake.errors import NETWORK_ERRORS, SourceUnavailableError, raise_if_unavailable

EFETCH_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
TOOL_NAME = "eu-fact-force"
MIN_INTERVAL = 0.35
TIMEOUT = 30

_last_request = 0.0
_sleep = time.sleep


def contact_email() -> str | None:
    """Optional contact address sent to NCBI; never hardcoded, omitted when unset."""
    return os.environ.get("CONTACT_EMAIL", "").strip() or None


def _wait_turn() -> None:
    global _last_request
    remaining = MIN_INTERVAL - (time.monotonic() - _last_request)
    if remaining > 0:
        _sleep(remaining)
    _last_request = time.monotonic()


def fetch_pmc_article(pmcid: str, *, session=None) -> str:
    """Return the JATS XML of one PubMed Central article ("PMC123" or "123")."""
    params = {
        "db": "pmc",
        "id": pmcid.strip().upper().removeprefix("PMC"),
        "retmode": "xml",
        "tool": TOOL_NAME,
    }
    email = contact_email()
    if email:
        params["email"] = email

    _wait_turn()
    try:
        response = (session or requests).get(EFETCH_URL, params=params, timeout=TIMEOUT)
    except NETWORK_ERRORS as exc:
        raise SourceUnavailableError(f"NCBI unreachable: {exc}") from exc

    status = response.status_code
    raise_if_unavailable("NCBI", status)
    if status >= 400:
        raise ValueError(f"NCBI returned HTTP {status} for PMC{params['id']}")
    return response.text
