"""List the open-access EJPH research articles of a date window from OpenAlex."""

import logging
import re
from dataclasses import dataclass, field
from datetime import date

import requests

from eu_fact_force.ingestion.data_collection.parsers.openalex import (
    OpenAlexMetadataParser,
)
from eu_fact_force.ingestion.intake.config import TOOL_NAME, contact_email
from eu_fact_force.ingestion.intake.errors import SourceUnavailableError, raise_if_unavailable

WORKS_URL = "https://api.openalex.org/works"
EJPH_ISSNS = "1101-1262|1464-360X"
TIMEOUT_SECONDS = 30
PAGE_SIZE = 200
MAX_RESULTS = 10_000  # OpenAlex's limit for page-number paging; cursor paging needs an API key
SELECT_FIELDS = ",".join(
    [
        "id",
        "doi",
        "title",
        "authorships",
        "publication_date",
        "ids",
        "best_oa_location",
        "locations",
        "primary_location",
        "open_access",
        "is_retracted",
        "type",
        "cited_by_count",
        "language",
        "mesh",
    ]
)

logger = logging.getLogger(__name__)
# Supplement abstracts: modern ckXXXX.NNN, or older NN.suppl_N.NN. Legacy articles (13.4.299) are real.
_CONFERENCE_ABSTRACT_DOI = re.compile(r"/(?:ck[a-z0-9]+\.\d+|\d+\.suppl_[^/]*)$", re.IGNORECASE)
_PMCID = re.compile(r"(?:PMC)?(\d+)/?$", re.IGNORECASE)
_parser = OpenAlexMetadataParser()


@dataclass(frozen=True)
class EjphWork:
    doi: str
    title: str
    authors: list[dict]
    publication_date: date
    pmcid: str | None
    license: str
    pdf_url: str | None
    metadata: dict


@dataclass
class ListingResult:
    works: list[EjphWork] = field(default_factory=list)
    skipped_no_doi: int = 0
    skipped_conference_abstracts: int = 0
    skipped_no_date: int = 0


def _pmcid(raw: dict) -> str | None:
    """OpenAlex gives ``https://www.ncbi.nlm.nih.gov/pmc/articles/<digits>`` (no PMC prefix); also accept PMC<digits>."""
    match = _PMCID.search((raw.get("ids") or {}).get("pmcid") or "")
    return f"PMC{match.group(1)}" if match else None


def _pdf_url(raw: dict) -> str | None:
    for location in [raw.get("best_oa_location")] + (raw.get("locations") or []):
        url = (location or {}).get("pdf_url")
        if url:
            return url
    return None


def _to_work(raw: dict, doi: str) -> EjphWork:
    published = date.fromisoformat(raw["publication_date"])
    authors = _parser._get_authors(raw)
    metadata = {
        "found": True,
        "sources": ["OpenAlex"],
        "title": raw.get("title"),
        "authors": authors,
        "journal": _parser._get_journal(raw),
        "publication date": published.isoformat(),
        "status": "retracted" if raw.get("is_retracted") else "published",
        "doi": doi,
        "link": _parser._get_link(raw),
        "document type": raw.get("type"),
        "document subtypes": None,
        "cited by count": raw.get("cited_by_count"),
        "open access": True,
        "language": raw.get("language"),
        "abstract": None,
        "keywords": _parser._get_keywords(raw),
        "cited articles": [],
    }
    return EjphWork(
        doi=doi,
        title=raw.get("title") or "",
        authors=authors,
        publication_date=published,
        pmcid=_pmcid(raw),
        license=((raw.get("best_oa_location") or {}).get("license") or "").lower(),
        pdf_url=_pdf_url(raw),
        metadata=metadata,
    )


def _fetch_page(session, params: dict) -> dict:
    try:
        response = session.get(
            WORKS_URL,
            params=params,
            timeout=TIMEOUT_SECONDS,
            headers={"User-Agent": TOOL_NAME},
        )
    except (requests.Timeout, requests.ConnectionError) as exc:
        raise SourceUnavailableError(f"OpenAlex unreachable: {exc}") from exc
    status = response.status_code
    raise_if_unavailable("OpenAlex", status)
    if status >= 400:
        raise ValueError(f"OpenAlex rejected the listing request: HTTP {status}")
    try:
        return response.json()
    except ValueError as exc:
        raise SourceUnavailableError("OpenAlex returned an unreadable response") from exc


def list_ejph_works(start: date, end: date, *, session=None) -> ListingResult:
    """Open-access EJPH research articles published in [start, end], newest first."""
    session = session or requests.Session()
    params = {
        "filter": ",".join(
            [
                f"primary_location.source.issn:{EJPH_ISSNS}",
                "type:article",
                "is_oa:true",
                f"from_publication_date:{start.isoformat()}",
                f"to_publication_date:{end.isoformat()}",
            ]
        ),
        "per-page": PAGE_SIZE,
        "select": SELECT_FIELDS,
        "sort": "publication_date:desc",
        "page": 1,
    }
    if email := contact_email():
        params["mailto"] = email

    result = ListingResult()
    seen: set[str] = set()
    while True:
        payload = _fetch_page(session, params)
        page_results = payload.get("results", [])
        for raw in page_results:
            if not (raw.get("open_access") or {}).get("is_oa"):
                continue
            doi = (raw.get("doi") or "").removeprefix("https://doi.org/").lower()
            if not doi:
                result.skipped_no_doi += 1
                continue
            if _CONFERENCE_ABSTRACT_DOI.search(doi):
                # Supplement abstracts are typed "article" but carry a dotted number (ckae144.263).
                result.skipped_conference_abstracts += 1
                continue
            if not raw.get("publication_date"):
                result.skipped_no_date += 1
                continue
            if doi in seen:
                continue
            seen.add(doi)
            result.works.append(_to_work(raw, doi))
        if len(page_results) < PAGE_SIZE:
            break
        if params["page"] * PAGE_SIZE >= MAX_RESULTS:
            logger.warning("OpenAlex listing cut at %s results for %s to %s", MAX_RESULTS, start, end)
            break
        params["page"] += 1
    result.works.sort(key=lambda w: w.publication_date, reverse=True)
    return result
