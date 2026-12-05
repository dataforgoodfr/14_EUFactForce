"""The ingest_ejph command and its progress view."""

from datetime import date, datetime, timezone
from io import StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from eu_fact_force.ingestion.intake import ejph
from eu_fact_force.ingestion.models import Document, IngestionRun, IntakeProgress
from tests.factories import DocumentFactory, IngestionRunFactory


def _article(doi, year, run_status, text_source="", success_kind=None):
    doc = DocumentFactory(
        doi=doi,
        publication_date=date(year, 6, 1),
        text_source=text_source,
        external_ids={"intake": "ejph"},
    )
    IngestionRunFactory(
        document=doc,
        status=run_status,
        success_kind=success_kind,
        input_identifier=doi,
    )
    return doc


def _run(*args, **kwargs):
    out, err = StringIO(), StringIO()
    call_command("ingest_ejph", *args, stdout=out, stderr=err, **kwargs)
    return out.getvalue(), err.getvalue()


@pytest.mark.django_db
def test_status_counts_outcomes_per_year_and_in_total():
    ok = IngestionRun.Status.SUCCESS
    _article("10.1/a", 2025, ok, Document.TextSource.PMC_XML, IngestionRun.SuccessKind.FULL)
    _article("10.1/b", 2025, ok, "", IngestionRun.SuccessKind.METADATA_ONLY)
    _article("10.1/c", 2025, IngestionRun.Status.WAITING)
    _article("10.1/d", 2024, IngestionRun.Status.FAILED)
    IntakeProgress.objects.create(window="backfill:2025", status=IntakeProgress.Status.COMPLETE, listed_count=3)

    summary = ejph.status_summary()

    assert summary["totals"] == {"full_text": 1, "metadata_only": 1, "waiting": 1, "failed": 1, "running": 0}
    by_year = {row["year"]: row for row in summary["years"]}
    assert by_year[2025]["complete"] is True and by_year[2025]["listed"] == 3
    assert by_year[2025]["full_text"] == 1 and by_year[2025]["waiting"] == 1
    assert by_year[2024]["failed"] == 1 and by_year[2024]["complete"] is False
    assert summary["milestone"] == {"full_text": 1, "target": 100}


@pytest.mark.django_db
def test_status_with_nothing_ingested_prints_zeros():
    out, _ = _run("--status")
    assert "Milestone: 0/100" in out
    assert "full_text=0" in out
    assert "Last sync: never" in out


@pytest.mark.django_db
def test_status_milestone_counts_only_intake_articles_with_full_text():
    ok = IngestionRun.Status.SUCCESS
    _article("10.1/e", 2025, ok, Document.TextSource.PMC_XML, IngestionRun.SuccessKind.FULL)
    seed = DocumentFactory(doi="10.1/seed", text_source=Document.TextSource.PDF)
    IngestionRunFactory(document=seed, status=ok, success_kind=IngestionRun.SuccessKind.FULL, input_identifier="10.1/seed")

    out, _ = _run("--status")

    assert "Milestone: 1/100" in out


@pytest.mark.django_db
def test_status_reports_the_last_sync_time():
    IntakeProgress.objects.create(
        window="sync",
        status=IntakeProgress.Status.COMPLETE,
        last_run_at=datetime(2026, 12, 1, 8, 30, tzinfo=timezone.utc),
    )
    out, _ = _run("--status")
    assert "Last sync: 2026-12-01 08:30 UTC" in out


@pytest.mark.django_db
def test_backfill_passes_the_budget_and_prints_the_counts():
    report = ejph.PassReport(full_text=2, metadata_only=1, waiting=1)
    with patch.object(ejph, "backfill", return_value=report) as backfill:
        out, _ = _run("--backfill", "--max-articles", "5", "--max-minutes", "2")

    budget = backfill.call_args.args[0]
    assert budget.max_articles == 5 and budget.max_seconds == 120
    assert "full_text=2 metadata_only=1 waiting=1 failed=0" in out


@pytest.mark.django_db
def test_sync_runs_the_sync_pass():
    with patch.object(ejph, "sync", return_value=ejph.PassReport()) as sync:
        _run("--sync")
    sync.assert_called_once()


@pytest.mark.django_db
def test_an_unreachable_source_is_reported_without_an_error_exit():
    with patch.object(ejph, "backfill", return_value=ejph.PassReport(source_unavailable=True)):
        out, err = _run("--backfill")
    assert "unreachable" in err
    assert "Done." in out


@pytest.mark.django_db
def test_a_budget_stop_says_the_next_run_resumes():
    with patch.object(ejph, "backfill", return_value=ejph.PassReport(stopped_by_budget=True)):
        out, _ = _run("--backfill", "--max-articles", "1")
    assert "resumes where this one stopped" in out


def test_a_mode_is_required():
    with pytest.raises(CommandError):
        call_command("ingest_ejph")


def test_year_only_applies_to_backfill():
    with pytest.raises(CommandError):
        call_command("ingest_ejph", "--sync", "--year", "2020")


@pytest.mark.django_db
def test_covers_ae5_articles_can_be_listed_and_removed_by_licence():
    from eu_fact_force.ingestion.admin import DocumentAdmin
    from eu_fact_force.ingestion.models import DocumentChunk
    from tests.factories import DocumentChunkFactory

    assert "license" in DocumentAdmin.list_filter
    keep = DocumentFactory(doi="10.1/keep", license="cc-by")
    drop = DocumentFactory(doi="10.1/drop", license="cc-by-nc-nd")
    IngestionRunFactory(document=drop, input_identifier="10.1/drop")
    DocumentChunkFactory(document=drop)
    DocumentChunkFactory(document=keep)

    assert list(Document.objects.filter(license="cc-by-nc-nd")) == [drop]
    Document.objects.filter(license="cc-by-nc-nd").delete()

    assert not DocumentChunk.objects.filter(document_id=drop.pk).exists()
    assert not IngestionRun.objects.filter(input_identifier="10.1/drop").exists()
    assert DocumentChunk.objects.filter(document=keep).count() == 1
