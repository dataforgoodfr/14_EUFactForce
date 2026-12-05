"""The EJPH backfill and sync passes: ordering, budgets, outages, completion, resume."""

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from eu_fact_force.ingestion.intake import ejph
from eu_fact_force.ingestion.intake.errors import SourceUnavailableError
from eu_fact_force.ingestion.intake.openalex_listing import EjphWork, ListingResult
from eu_fact_force.ingestion.models import Document, IngestionRun, IntakeProgress
from eu_fact_force.ingestion.services import IngestionInProgressError
from tests.factories import DocumentFactory, IngestionRunFactory

TODAY = date(2026, 12, 5)
FIXTURES = Path(__file__).parent / "fixtures"
JATS_FULL = (FIXTURES / "jats_full.xml").read_text()


def _work(n: int, year: int = 2025, month: int = 6, **overrides) -> EjphWork:
    fields = {
        "doi": f"10.1093/eurpub/w{year}-{n}",
        "title": f"Article {n}",
        "authors": [],
        "publication_date": date(year, month, min(n, 28)),
        "pmcid": f"PMC{1000 + n}",
        "license": "cc-by",
        "pdf_url": None,
        "metadata": {"found": True, "title": f"Article {n}", "authors": [], "keywords": []},
    }
    fields.update(overrides)
    return EjphWork(**fields)


@pytest.fixture(autouse=True)
def no_cooldown(monkeypatch):
    monkeypatch.setattr(ejph, "WAITING_COOLDOWN", timedelta(0))
    monkeypatch.setattr(ejph, "FAILED_COOLDOWN", timedelta(0))


@pytest.fixture
def network():
    """Offline stand-ins for OpenAlex listing, NCBI and the heavy pipeline steps."""
    listings: dict[tuple[date, date], list[EjphWork]] = {}

    def fake_list(start, end, **kwargs):
        calls.append((start, end))
        works = [w for (s, e), ws in listings.items() for w in ws if start <= w.publication_date <= end]
        works.sort(key=lambda w: w.publication_date, reverse=True)
        return ListingResult(works=works, skipped_no_doi=0)

    calls: list[tuple[date, date]] = []
    with (
        patch("eu_fact_force.ingestion.intake.ejph.list_ejph_works", side_effect=fake_list) as lister,
        patch("eu_fact_force.ingestion.services.fetch_pmc_article", return_value=JATS_FULL) as pmc,
        patch("eu_fact_force.ingestion.services.add_embeddings"),
    ):
        yield {"listings": listings, "calls": calls, "pmc": pmc, "lister": lister}


def _add(network, *works):
    network["listings"].setdefault((date.min, date.max), []).extend(works)


def _budget(max_articles=None):
    return ejph.Budget(max_articles=max_articles)


@pytest.mark.django_db
def test_backfill_goes_newest_year_first_and_newest_article_first_within_a_year(network):
    _add(network, _work(1, 2025, 2), _work(2, 2025, 9), _work(3, 2024, 5))
    order = []
    real = ejph.ingest_listed_work
    with patch.object(ejph, "ingest_listed_work", side_effect=lambda w: order.append(w.doi) or real(w)):
        ejph.backfill(_budget(), today=TODAY, floor_year=2024)

    assert order == ["10.1093/eurpub/w2025-2", "10.1093/eurpub/w2025-1", "10.1093/eurpub/w2024-3"]


@pytest.mark.django_db
def test_covers_ae6_a_completed_year_is_skipped_and_creates_no_duplicates(network):
    _add(network, _work(1, 2025), _work(2, 2025))
    ejph.backfill(_budget(), today=TODAY, floor_year=2025)
    assert IntakeProgress.objects.get(window="backfill:2025").status == IntakeProgress.Status.COMPLETE
    listed_before = len(network["calls"])
    docs_before = Document.objects.count()

    report = ejph.backfill(_budget(), today=TODAY, floor_year=2025)

    assert Document.objects.count() == docs_before == 2
    assert report.full_text == 0 and report.metadata_only == 0
    assert (date(2025, 1, 1), date(2025, 12, 31)) not in network["calls"][listed_before:]


@pytest.mark.django_db
def test_a_pass_stopped_by_the_article_budget_resumes_where_it_stopped(network):
    _add(network, _work(1), _work(2), _work(3))

    first = ejph.backfill(_budget(2), today=TODAY, floor_year=2025)
    assert first.stopped_by_budget is True
    assert Document.objects.count() == 2
    assert IntakeProgress.objects.get(window="backfill:2025").status == IntakeProgress.Status.PENDING

    second = ejph.backfill(_budget(2), today=TODAY, floor_year=2025)
    assert Document.objects.count() == 3
    assert second.full_text == 1
    assert IntakeProgress.objects.get(window="backfill:2025").status == IntakeProgress.Status.COMPLETE


@pytest.mark.django_db
def test_covers_ae3_unreachable_source_leaves_articles_waiting_and_a_later_pass_ingests_them(network):
    _add(network, _work(1), _work(2), _work(3))
    unreachable = {"PMC1002"}

    def fetch(pmcid):
        if pmcid in unreachable:
            raise SourceUnavailableError("NCBI unreachable")
        return JATS_FULL

    network["pmc"].side_effect = fetch
    first = ejph.backfill(_budget(), today=TODAY, floor_year=2025)

    assert first.waiting == 1 and first.full_text == 2 and first.failed == 0
    waiting = IngestionRun.objects.get(document__doi="10.1093/eurpub/w2025-2")
    assert waiting.status == IngestionRun.Status.WAITING
    assert IntakeProgress.objects.get(window="backfill:2025").status == IntakeProgress.Status.PENDING

    unreachable.clear()
    second = ejph.backfill(_budget(), today=TODAY, floor_year=2025)

    assert second.full_text == 1 and second.waiting == 0
    assert IntakeProgress.objects.get(window="backfill:2025").status == IntakeProgress.Status.COMPLETE
    assert not IngestionRun.objects.filter(status=IngestionRun.Status.FAILED).exists()


@pytest.mark.django_db
def test_covers_ae4_metadata_only_articles_are_counted_and_do_not_block_the_year(network):
    _add(network, _work(1, pmcid=None, pdf_url=None))
    report = ejph.backfill(_budget(), today=TODAY, floor_year=2025)

    assert report.metadata_only == 1
    assert IntakeProgress.objects.get(window="backfill:2025").status == IntakeProgress.Status.COMPLETE


@pytest.mark.django_db
def test_a_failing_article_is_counted_and_does_not_stop_the_pass(network):
    _add(network, _work(1), _work(2))
    real = ejph.ingest_listed_work

    def flaky(work):
        if work.doi.endswith("-2"):
            raise RuntimeError("boom")
        return real(work)

    with patch.object(ejph, "ingest_listed_work", side_effect=flaky):
        report = ejph.backfill(_budget(), today=TODAY, floor_year=2025)

    assert report.failed == 1 and report.full_text == 1


@pytest.mark.django_db
def test_a_year_with_a_failed_article_below_the_cap_is_not_complete_but_at_the_cap_it_is(network):
    _add(network, _work(1), _work(2))
    real = ejph.ingest_listed_work

    def second_always_fails(work):
        if work.doi.endswith("-2"):
            raise RuntimeError("broken record")
        return real(work)

    with patch.object(ejph, "ingest_listed_work", side_effect=second_always_fails):
        ejph.backfill(_budget(), today=TODAY, floor_year=2025)
        assert IntakeProgress.objects.get(window="backfill:2025").status == IntakeProgress.Status.PENDING
        _failed_runs_for_stub("10.1093/eurpub/w2025-2", ejph.FAILED_RUN_CAP)
        ejph.backfill(_budget(), today=TODAY, floor_year=2025)

    assert IntakeProgress.objects.get(window="backfill:2025").status == IntakeProgress.Status.COMPLETE


def _failed_runs_for_stub(doi, n):
    doc, _ = Document.objects.get_or_create(doi=doi, defaults={"title": ""})
    for _ in range(n):
        IngestionRunFactory(document=doc, status=IngestionRun.Status.FAILED, input_identifier=doi)


@pytest.mark.django_db
def test_an_article_at_the_cap_is_still_retried_after_waiting_ones_and_before_new_ones(network):
    waiting_work, failed_work, new_work = _work(1), _work(2), _work(3)
    _add(network, waiting_work, failed_work, new_work)
    waiting_doc = DocumentFactory(doi=waiting_work.doi, publication_date=waiting_work.publication_date)
    IngestionRunFactory(document=waiting_doc, status=IngestionRun.Status.WAITING, input_identifier=waiting_work.doi)
    failed_doc = DocumentFactory(doi=failed_work.doi, publication_date=failed_work.publication_date)
    for _ in range(ejph.FAILED_RUN_CAP):
        IngestionRunFactory(document=failed_doc, status=IngestionRun.Status.FAILED, input_identifier=failed_work.doi)

    order = []
    real = ejph.ingest_listed_work
    with patch.object(ejph, "ingest_listed_work", side_effect=lambda w: order.append(w.doi) or real(w)):
        ejph.backfill(_budget(), today=TODAY, floor_year=2025)

    assert order[:3] == [waiting_work.doi, failed_work.doi, new_work.doi]


@pytest.mark.django_db
def test_an_article_is_not_ingested_twice_within_one_pass(network):
    _add(network, _work(1))
    doc = DocumentFactory(doi=_work(1).doi, publication_date=date(2025, 6, 1))
    IngestionRunFactory(document=doc, status=IngestionRun.Status.WAITING, input_identifier=_work(1).doi)
    network["pmc"].side_effect = SourceUnavailableError("NCBI unreachable")

    with patch.object(ejph, "ingest_listed_work", wraps=ejph.ingest_listed_work) as spy:
        report = ejph.backfill(_budget(), today=TODAY, floor_year=2025)

    assert spy.call_count == 1
    assert report.waiting == 1


@pytest.mark.django_db
def test_an_article_another_process_is_ingesting_is_counted_not_failed(network):
    _add(network, _work(1))
    with patch.object(ejph, "ingest_listed_work", side_effect=IngestionInProgressError("busy")):
        report = ejph.backfill(_budget(), today=TODAY, floor_year=2025)

    assert report.in_progress == 1 and report.failed == 0


@pytest.mark.django_db
def test_an_unreachable_listing_stops_the_pass_without_marking_the_year(network):
    network["lister"].side_effect = SourceUnavailableError("OpenAlex returned HTTP 503")

    report = ejph.backfill(_budget(), today=TODAY, floor_year=2025)

    assert report.source_unavailable is True
    assert not IntakeProgress.objects.filter(status=IntakeProgress.Status.COMPLETE).exists()


@pytest.mark.django_db
def test_the_first_sync_lists_the_trailing_sixty_days(network):
    ejph.sync(_budget(), today=TODAY)

    assert network["calls"][-1] == (TODAY - timedelta(days=ejph.SYNC_FIRST_WINDOW_DAYS), TODAY)


@pytest.mark.django_db
def test_a_later_sync_starts_from_the_last_successful_sync_minus_the_overlap(network):
    last = datetime(2026, 11, 20, 9, 0, tzinfo=timezone.utc)
    IntakeProgress.objects.create(window="sync", status=IntakeProgress.Status.COMPLETE, last_run_at=last)

    ejph.sync(_budget(), today=TODAY)

    assert network["calls"][-1] == (date(2026, 11, 20) - timedelta(days=ejph.SYNC_OVERLAP_DAYS), TODAY)


@pytest.mark.django_db
def test_sync_ingests_only_new_articles_and_records_the_run(network):
    _add(network, _work(1, 2026, 11), _work(2, 2026, 12))
    ejph.sync(_budget(), today=TODAY)
    docs_before = Document.objects.count()

    report = ejph.sync(_budget(), today=TODAY)

    assert docs_before == 2 and Document.objects.count() == 2
    assert report.full_text == 0
    assert IntakeProgress.objects.get(window="sync").last_run_at is not None


@pytest.mark.django_db
def test_a_sync_stopped_by_the_budget_does_not_advance_its_start(network):
    _add(network, _work(1, 2026, 11), _work(2, 2026, 12))

    report = ejph.sync(_budget(1), today=TODAY)

    assert report.stopped_by_budget is True
    assert IntakeProgress.objects.get(window="sync").last_run_at is None


@pytest.mark.django_db
def test_outstanding_waiting_articles_of_a_completed_year_are_retried_by_the_next_pass(network):
    work = _work(1, 2024)
    _add(network, work)
    doc = DocumentFactory(doi=work.doi, publication_date=work.publication_date)
    IngestionRunFactory(document=doc, status=IngestionRun.Status.WAITING, input_identifier=work.doi)
    IntakeProgress.objects.create(window="backfill:2024", status=IntakeProgress.Status.COMPLETE)

    report = ejph.sync(_budget(), today=TODAY)

    assert report.full_text == 1
    latest = doc.ingestion_runs.order_by("-created_at", "-id").first()
    assert latest.status == IngestionRun.Status.SUCCESS


@pytest.mark.django_db
def test_a_waiting_article_is_left_alone_while_it_cools_off_and_retried_after(network, monkeypatch):
    work = _work(1)
    _add(network, work)
    network["pmc"].side_effect = SourceUnavailableError("NCBI unreachable")
    ejph.backfill(_budget(), today=TODAY, floor_year=2025)
    assert article_waiting(work.doi)

    monkeypatch.setattr(ejph, "WAITING_COOLDOWN", timedelta(hours=6))
    network["pmc"].side_effect = None
    network["pmc"].return_value = JATS_FULL
    cooling = ejph.backfill(_budget(), today=TODAY, floor_year=2025)
    assert cooling.full_text == 0 and article_waiting(work.doi)

    monkeypatch.setattr(ejph, "WAITING_COOLDOWN", timedelta(0))
    later = ejph.backfill(_budget(), today=TODAY, floor_year=2025)
    assert later.full_text == 1


def article_waiting(doi) -> bool:
    return ejph.article_state(doi) == ejph.WAITING


@pytest.mark.django_db
def test_waiting_outcomes_do_not_use_up_the_article_budget(network):
    _add(network, _work(3), _work(2), _work(1))
    newest_unreachable = "PMC1003"

    def fetch(pmcid):
        if pmcid == newest_unreachable:
            raise SourceUnavailableError("not deposited yet")
        return JATS_FULL

    network["pmc"].side_effect = fetch
    report = ejph.backfill(_budget(1), today=TODAY, floor_year=2025)

    assert report.waiting == 1 and report.full_text == 1
    assert Document.objects.filter(doi="10.1093/eurpub/w2025-2").exists()
    assert not Document.objects.filter(doi="10.1093/eurpub/w2025-1").exists()


@pytest.mark.django_db
def test_a_capped_failed_article_is_still_retried_but_only_once_a_day(network, monkeypatch):
    work = _work(1)
    _add(network, work)
    doc = DocumentFactory(doi=work.doi, publication_date=work.publication_date)
    for _ in range(ejph.FAILED_RUN_CAP):
        IngestionRunFactory(document=doc, status=IngestionRun.Status.FAILED, input_identifier=work.doi)

    monkeypatch.setattr(ejph, "FAILED_COOLDOWN", timedelta(hours=24))
    with patch.object(ejph, "ingest_listed_work", wraps=ejph.ingest_listed_work) as spy:
        ejph.backfill(_budget(), today=TODAY, floor_year=2025)
    assert spy.call_count == 0

    monkeypatch.setattr(ejph, "FAILED_COOLDOWN", timedelta(0))
    report = ejph.backfill(_budget(), today=TODAY, floor_year=2025)
    assert report.full_text == 1


@pytest.mark.django_db
def test_an_article_that_failed_fewer_than_the_cap_is_retried_without_resting(network, monkeypatch):
    work = _work(1)
    _add(network, work)
    doc = DocumentFactory(doi=work.doi, publication_date=work.publication_date)
    IngestionRunFactory(document=doc, status=IngestionRun.Status.FAILED, input_identifier=work.doi)

    monkeypatch.setattr(ejph, "FAILED_COOLDOWN", timedelta(hours=24))
    report = ejph.backfill(_budget(), today=TODAY, floor_year=2025)

    assert report.full_text == 1


@pytest.mark.django_db
def test_capped_failed_articles_do_not_starve_new_ones_under_a_small_budget(network, monkeypatch):
    poison = [_work(n) for n in (10, 11, 12)]
    new = _work(1)
    _add(network, new, *poison)
    for work in poison:
        doc = DocumentFactory(doi=work.doi, publication_date=work.publication_date)
        for _ in range(ejph.FAILED_RUN_CAP):
            IngestionRunFactory(document=doc, status=IngestionRun.Status.FAILED, input_identifier=work.doi)

    monkeypatch.setattr(ejph, "FAILED_COOLDOWN", timedelta(hours=24))
    report = ejph.backfill(_budget(1), today=TODAY, floor_year=2025)

    assert report.full_text == 1
    assert Document.objects.get(doi=new.doi).latest_run().status == IngestionRun.Status.SUCCESS


@pytest.mark.django_db
def test_covers_r12_a_source_outage_ends_the_pass_after_a_few_articles_not_hundreds(network):
    _add(network, *[_work(n) for n in range(1, 13)])
    network["pmc"].side_effect = SourceUnavailableError("NCBI unreachable")

    report = ejph.backfill(_budget(), today=TODAY, floor_year=2025)

    assert report.source_unavailable is True
    assert report.waiting == ejph.OUTAGE_BREAKER
    assert network["pmc"].call_count == ejph.OUTAGE_BREAKER
    assert IntakeProgress.objects.get(window="backfill:2025").status == IntakeProgress.Status.PENDING


@pytest.mark.django_db
def test_isolated_unreachable_articles_do_not_trip_the_outage_breaker(network):
    _add(network, *[_work(n) for n in range(1, 13)])
    calls = {"n": 0}

    def flaky(pmcid):
        calls["n"] += 1
        if calls["n"] % 3 == 0:
            raise SourceUnavailableError("one slow host")
        return JATS_FULL

    network["pmc"].side_effect = flaky
    report = ejph.backfill(_budget(), today=TODAY, floor_year=2025)

    assert report.source_unavailable is False
    assert report.waiting == 4 and report.full_text == 8


def test_budget_stops_on_time_as_well_as_on_count(monkeypatch):
    clock = {"now": 100.0}
    monkeypatch.setattr(ejph.time, "monotonic", lambda: clock["now"])
    budget = ejph.Budget(max_seconds=60)
    assert budget.exhausted is False
    clock["now"] = 159.9
    assert budget.exhausted is False
    clock["now"] = 160.0
    assert budget.exhausted is True


@pytest.mark.django_db
def test_a_backfill_stops_when_its_time_budget_is_spent(network, monkeypatch):
    _add(network, _work(1), _work(2), _work(3))
    clock = {"now": 0.0}
    monkeypatch.setattr(ejph.time, "monotonic", lambda: clock["now"])
    real = ejph.ingest_listed_work

    def slow(work):
        clock["now"] += 40
        return real(work)

    with patch.object(ejph, "ingest_listed_work", side_effect=slow):
        report = ejph.backfill(ejph.Budget(max_seconds=60), today=TODAY, floor_year=2025)

    assert report.stopped_by_budget is True
    assert report.full_text == 2


@pytest.mark.django_db
def test_sync_with_an_unreachable_listing_does_not_advance_its_start(network):
    network["lister"].side_effect = SourceUnavailableError("OpenAlex returned HTTP 503")

    report = ejph.sync(_budget(), today=TODAY)

    assert report.source_unavailable is True
    assert IntakeProgress.objects.get(window="sync").last_run_at is None

