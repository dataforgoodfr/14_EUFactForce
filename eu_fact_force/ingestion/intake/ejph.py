"""Automatic EJPH intake: a year-by-year backfill and a weekly sync, both bounded and resumable.

Each pass lists the open-access EJPH research articles of a window from OpenAlex and
ingests the ones not yet ingested. Progress lives in the database (``IntakeProgress``
and each article's run history), so a stopped pass resumes where it stopped and a
source outage leaves articles ``waiting`` instead of failing them.
"""

import logging
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from django.db.models import OuterRef, Subquery

from eu_fact_force.ingestion.intake.errors import SourceUnavailableError
from eu_fact_force.ingestion.intake.openalex_listing import EjphWork, list_ejph_works
from eu_fact_force.ingestion.models import Document, IngestionRun, IntakeProgress
from eu_fact_force.ingestion.services import (
    DuplicateDOIError,
    IngestionInProgressError,
    ingest_listed_work,
)

logger = logging.getLogger(__name__)

FAILED_RUN_CAP = 3
WAITING_COOLDOWN = timedelta(hours=6)
FAILED_COOLDOWN = timedelta(hours=24)  # for articles that already failed FAILED_RUN_CAP times
OUTAGE_BREAKER = 5  # consecutive unreachable-source outcomes that end a pass
SYNC_FIRST_WINDOW_DAYS = 60
SYNC_OVERLAP_DAYS = 14
BACKFILL_FLOOR_YEAR = 1991
MILESTONE_ARTICLES = 100

NEW, DONE, WAITING, FAILED, RUNNING = "new", "done", "waiting", "failed", "running"
_PRIORITY = {WAITING: 0, FAILED: 1, RUNNING: 2, NEW: 2}


@dataclass
class Budget:
    """How much one invocation may do: a number of articles and/or a time limit."""

    max_articles: int | None = None
    max_seconds: float | None = None
    _started: float = field(default_factory=lambda: time.monotonic())
    _used: int = 0

    @property
    def exhausted(self) -> bool:
        if self.max_articles is not None and self._used >= self.max_articles:
            return True
        return self.max_seconds is not None and time.monotonic() - self._started >= self.max_seconds

    def consume(self) -> None:
        self._used += 1


@dataclass
class PassReport:
    full_text: int = 0
    metadata_only: int = 0
    waiting: int = 0
    failed: int = 0
    in_progress: int = 0
    stopped_by_budget: bool = False
    source_unavailable: bool = False
    consecutive_waiting: int = 0
    seen: set = field(default_factory=set)

    def summary(self) -> str:
        return (
            f"Done. full_text={self.full_text} metadata_only={self.metadata_only} "
            f"waiting={self.waiting} failed={self.failed} in_progress={self.in_progress}"
        )


_STATE_BY_STATUS = {
    IngestionRun.Status.WAITING: WAITING,
    IngestionRun.Status.FAILED: FAILED,
    IngestionRun.Status.RUNNING: RUNNING,
}


def _assess(doi: str) -> tuple[str, IngestionRun | None]:
    """An article's state and latest run (a document with no runs is legacy data: done)."""
    document = Document.objects.filter(doi__iexact=doi).first()
    if document is None:
        return NEW, None
    latest = document.latest_run()
    if latest is None or latest.status == IngestionRun.Status.SUCCESS:
        return DONE, latest
    return _STATE_BY_STATUS[latest.status], latest


def article_state(doi: str) -> str:
    return _assess(doi)[0]


def _cooling_off(doi: str, state: str, latest: IngestionRun | None) -> bool:
    """True when the article was tried too recently to retry.

    A waiting article rests for WAITING_COOLDOWN. An article that already failed
    FAILED_RUN_CAP times is still retried (R10) but only once per FAILED_COOLDOWN, so a
    few broken articles cannot use up every pass.
    """
    if latest is None:
        return False
    if state == WAITING:
        cooldown = WAITING_COOLDOWN
    elif state == FAILED and _failed_run_count(doi) >= FAILED_RUN_CAP:
        cooldown = FAILED_COOLDOWN
    else:
        return False
    return datetime.now(timezone.utc) - latest.updated_at < cooldown


def _failed_run_count(doi: str) -> int:
    return IngestionRun.objects.filter(
        document__doi__iexact=doi, status=IngestionRun.Status.FAILED
    ).count()


def _is_settled(doi: str) -> bool:
    """Done for year-completion: ingested, or failed too often for a retry to be worth waiting on."""
    state = article_state(doi)
    return state == DONE or (state == FAILED and _failed_run_count(doi) >= FAILED_RUN_CAP)


def _attempt(work: EjphWork, report: PassReport) -> bool:
    """Try one article; True when it counts against the article budget (waiting does not)."""
    report.seen.add(work.doi.lower())
    try:
        run = ingest_listed_work(work)
    except DuplicateDOIError:
        return False
    except IngestionInProgressError:
        report.in_progress += 1
        return False
    except SourceUnavailableError as exc:
        logger.warning("Waiting on a source for %s: %s", work.doi, exc)
        report.waiting += 1
        report.consecutive_waiting += 1
        return False
    except Exception:
        logger.exception("Ingestion failed for %s", work.doi)
        report.failed += 1
        report.consecutive_waiting = 0
        return True
    report.consecutive_waiting = 0
    if run.success_kind == IngestionRun.SuccessKind.FULL:
        report.full_text += 1
    else:
        report.metadata_only += 1
    return True


def _process(works: list[EjphWork], budget: Budget, report: PassReport) -> bool:
    """Ingest what is not done, waiting first, then failed, then new, newest first.

    An article is skipped while it is still cooling off. A waiting outcome does not use up
    the article budget, so articles stuck on a slow source cannot starve the rest; instead
    OUTAGE_BREAKER unreachable outcomes in a row end the pass (the source is down).
    Returns False when the pass stopped before every article was attempted.
    """
    assessed = {w.doi: _assess(w.doi) for w in works if w.doi.lower() not in report.seen}
    pending = [
        w
        for w in works
        if w.doi in assessed
        and assessed[w.doi][0] != DONE
        and not _cooling_off(w.doi, *assessed[w.doi])
    ]
    pending.sort(key=lambda w: (_PRIORITY[assessed[w.doi][0]], -w.publication_date.toordinal()))
    for work in pending:
        if budget.exhausted:
            report.stopped_by_budget = True
            return False
        if _attempt(work, report):
            budget.consume()
        if report.consecutive_waiting >= OUTAGE_BREAKER:
            logger.warning("Stopping the pass after %s unreachable-source outcomes in a row.", OUTAGE_BREAKER)
            report.source_unavailable = True
            return False
    return True


def _progress(window: str) -> IntakeProgress:
    return IntakeProgress.objects.get_or_create(window=window)[0]


def _list_window(start: date, end: date, report: PassReport) -> list[EjphWork] | None:
    try:
        return list_ejph_works(start, end)
    except SourceUnavailableError as exc:
        logger.warning("OpenAlex is unreachable for %s to %s: %s", start, end, exc)
        report.source_unavailable = True
        return None


def _with_latest_status(documents):
    latest = IngestionRun.objects.filter(document=OuterRef("pk")).order_by("-created_at", "-id").values("status")[:1]
    return documents.annotate(latest_status=Subquery(latest))


def _retry_outstanding(budget: Budget, report: PassReport) -> None:
    """Retry articles whose latest run is waiting or failed, whatever year they fall in (R10)."""
    outstanding = _with_latest_status(Document.objects.filter(publication_date__isnull=False)).filter(
        latest_status__in=[IngestionRun.Status.WAITING, IngestionRun.Status.FAILED]
    )
    years = sorted(set(outstanding.order_by().values_list("publication_date__year", flat=True)), reverse=True)
    for year in years:
        if budget.exhausted:
            report.stopped_by_budget = True
            return
        works = _list_window(date(year, 1, 1), date(year, 12, 31), report)
        if works is None:
            return
        retryable = [w for w in works if article_state(w.doi) in (WAITING, FAILED)]
        if not _process(retryable, budget, report):
            return


def backfill(
    budget: Budget,
    *,
    today: date | None = None,
    floor_year: int = BACKFILL_FLOOR_YEAR,
    year: int | None = None,
) -> PassReport:
    """Work through the publication years, newest first, until the budget is spent."""
    today = today or date.today()
    report = PassReport()
    _retry_outstanding(budget, report)
    if report.stopped_by_budget or report.source_unavailable:
        return report

    years = [year] if year else range(today.year, floor_year - 1, -1)
    for current in years:
        progress = _progress(f"backfill:{current}")
        year_over = current < today.year  # a running year keeps getting new articles
        if year_over and progress.status == IntakeProgress.Status.COMPLETE and year is None:
            continue
        if budget.exhausted:
            report.stopped_by_budget = True
            return report
        works = _list_window(date(current, 1, 1), date(current, 12, 31), report)
        if works is None:
            return report
        finished = _process(works, budget, report)
        progress.listed_count = len(works)
        progress.last_run_at = datetime.now(timezone.utc)
        if not year_over:
            progress.status = IntakeProgress.Status.PENDING
        elif finished and all(_is_settled(w.doi) for w in works):
            progress.status = IntakeProgress.Status.COMPLETE
        progress.save()
        if not finished:
            return report
    return report


def sync(budget: Budget, *, today: date | None = None) -> PassReport:
    """Ingest articles published since the last successful sync, re-listing a short overlap."""
    today = today or date.today()
    report = PassReport()
    _retry_outstanding(budget, report)
    if report.stopped_by_budget or report.source_unavailable:
        return report

    progress = _progress("sync")
    if progress.last_run_at is not None:
        start = progress.last_run_at.date() - timedelta(days=SYNC_OVERLAP_DAYS)
    else:
        start = today - timedelta(days=SYNC_FIRST_WINDOW_DAYS)
    works = _list_window(start, today, report)
    if works is None:
        return report
    finished = _process(works, budget, report)
    progress.listed_count = len(works)
    if finished:
        progress.last_run_at = datetime.now(timezone.utc)
        progress.status = IntakeProgress.Status.COMPLETE
    progress.save()
    return report


def load_listed_dois(rows: list[dict]) -> PassReport:
    """Ingest the not-yet-ingested articles of a fixed list ({doi, year} rows), in list order."""
    report = PassReport()
    pending = [r for r in rows if article_state(r["doi"]) != DONE]
    works = {}
    for year in sorted({int(r["year"]) for r in pending}, reverse=True):
        listed = _list_window(date(year, 1, 1), date(year, 12, 31), report)
        if listed is None:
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


def status_summary() -> dict:
    """Per-year progress and overall outcome counts for the intake's articles."""
    documents = _with_latest_status(Document.objects.filter(external_ids__intake="ejph"))

    def outcome(document) -> str:
        if document.latest_status == IngestionRun.Status.SUCCESS:
            return "full_text" if document.text_source else "metadata_only"
        return document.latest_status or "running"

    empty = {"full_text": 0, "metadata_only": 0, "waiting": 0, "failed": 0, "running": 0}
    totals, per_year = dict(empty), {}
    for document in documents:
        key = outcome(document)
        totals[key] += 1
        year = document.publication_date.year if document.publication_date else 0
        per_year.setdefault(year, dict(empty))[key] += 1

    progress = {p.window: p for p in IntakeProgress.objects.all()}
    years = []
    for year in sorted(per_year, reverse=True):
        row = progress.get(f"backfill:{year}")
        years.append(
            {
                "year": year,
                "complete": bool(row and row.status == IntakeProgress.Status.COMPLETE),
                "listed": row.listed_count if row else 0,
                **per_year[year],
            }
        )
    sync_row = progress.get("sync")
    return {
        "years": years,
        "totals": totals,
        "milestone": {"full_text": totals["full_text"], "target": MILESTONE_ARTICLES},
        "last_sync": sync_row.last_run_at if sync_row else None,
    }
