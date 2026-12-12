"""Load the EJPH articles of the seed list (``data/seed/articles.csv``, the rows with a year) into the database.

OpenAlex gives each listed DOI its licence, PubMed Central id and PDF link; the text
comes from ``ingest_listed_work``. Articles already ingested are skipped, so running it
again retries what failed or was left waiting on an unreachable source.
"""

import logging
from dataclasses import dataclass
from datetime import date

from eu_fact_force.ingestion.intake.errors import SourceUnavailableError
from eu_fact_force.ingestion.intake.openalex_listing import EjphWork, list_ejph_works
from eu_fact_force.ingestion.models import Document, IngestionRun
from eu_fact_force.ingestion.services import (
    DuplicateDOIError,
    IngestionInProgressError,
    ingest_listed_work,
)

logger = logging.getLogger(__name__)

OUTAGE_BREAKER = 5  # consecutive unreachable-source outcomes that end the load


@dataclass
class PassReport:
    full_text: int = 0
    metadata_only: int = 0
    waiting: int = 0
    failed: int = 0
    in_progress: int = 0
    source_unavailable: bool = False
    consecutive_waiting: int = 0

    def summary(self) -> str:
        return (
            f"Done. full_text={self.full_text} metadata_only={self.metadata_only} "
            f"waiting={self.waiting} failed={self.failed} in_progress={self.in_progress}"
        )


def _is_done(doi: str) -> bool:
    """Ingested already (a document with no runs is legacy data: done)."""
    document = Document.objects.filter(doi__iexact=doi).first()
    if document is None:
        return False
    latest = document.latest_run()
    return latest is None or latest.status == IngestionRun.Status.SUCCESS


def _attempt(work: EjphWork, report: PassReport) -> None:
    try:
        run = ingest_listed_work(work)
    except DuplicateDOIError:
        return
    except IngestionInProgressError:
        report.in_progress += 1
        return
    except SourceUnavailableError as exc:
        logger.warning("Waiting on a source for %s: %s", work.doi, exc)
        report.waiting += 1
        report.consecutive_waiting += 1
        return
    except Exception:
        logger.exception("Ingestion failed for %s", work.doi)
        report.failed += 1
        report.consecutive_waiting = 0
        return
    report.consecutive_waiting = 0
    if run.success_kind == IngestionRun.SuccessKind.FULL:
        report.full_text += 1
    else:
        report.metadata_only += 1


def load_listed_dois(rows: list[dict]) -> PassReport:
    """Ingest the not-yet-ingested articles of a fixed list ({doi, year} rows), in list order."""
    report = PassReport()
    pending = [r for r in rows if not _is_done(r["doi"])]
    works = {}
    for year in sorted({int(r["year"]) for r in pending}, reverse=True):
        try:
            listed = list_ejph_works(date(year, 1, 1), date(year, 12, 31))
        except SourceUnavailableError as exc:
            logger.warning("OpenAlex is unreachable for %s: %s", year, exc)
            report.source_unavailable = True
            return report
        works.update({w.doi.lower(): w for w in listed})
    for row in pending:
        work = works.get(row["doi"].lower())
        if work is None:
            logger.warning("%s is no longer listed by OpenAlex (it may have been retracted).", row["doi"])
            report.failed += 1
            continue
        _attempt(work, report)
        if report.consecutive_waiting >= OUTAGE_BREAKER:
            report.source_unavailable = True
            break
    return report
