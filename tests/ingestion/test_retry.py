"""Retry-safe ingestion: a failed or abandoned DOI is retried, a successful one is a duplicate."""

from pathlib import Path
from unittest.mock import patch

import psycopg
import pytest
from django.db import connection
from django.test import RequestFactory

from eu_fact_force.ingestion import views
from eu_fact_force.ingestion.locks import lock_key
from eu_fact_force.ingestion.models import (
    Author,
    Document,
    DocumentChunk,
    IngestionRun,
    ParsedArtifact,
    SourceFile,
)
from eu_fact_force.ingestion.services import (
    DuplicateDOIError,
    IngestionInProgressError,
    NoDOIFoundError,
    ingest_by_doi,
    ingest_by_pdf,
)
from tests.factories import DocumentFactory, IngestionRunFactory

_METADATA = {
    "found": True,
    "title": "Retry Study",
    "authors": [{"name": "Alice Smith", "orcid": None}],
    "keywords": ["retry"],
}

_PARSE_RESULT = {
    "docling_output": {"pages": 1},
    "postprocessed_text": "Text.",
    "parser_config": {"docling_version": "2.0"},
    "chunks": ["First chunk.", "Second chunk."],
}


def _fake_save_file_to_s3(file_path):
    return f"ingestion/sources/{Path(file_path).name}"


@pytest.fixture
def pipeline():
    """Patch every external dependency of ingest_by_doi; yield the mocks."""
    with (
        patch("eu_fact_force.ingestion.services.fetch_all", return_value=_METADATA) as fetch,
        patch("eu_fact_force.ingestion.services._download_pdf", return_value=Path("/tmp/fake.pdf")) as download,
        patch("eu_fact_force.ingestion.models.save_file_to_s3", side_effect=_fake_save_file_to_s3),
        patch("eu_fact_force.ingestion.services.parse_source_file", return_value=_PARSE_RESULT),
        patch("eu_fact_force.ingestion.services.add_embeddings") as embed,
    ):
        yield {"fetch": fetch, "download": download, "embed": embed}


@pytest.mark.django_db
def test_covers_ae1_failed_doi_is_retried_without_a_duplicate_error(pipeline):
    doi = "10.1234/retry-after-failure"
    pipeline["fetch"].side_effect = RuntimeError("API timeout")
    with pytest.raises(RuntimeError):
        ingest_by_doi(doi)
    failed_run = IngestionRun.objects.get(document__doi=doi)
    assert failed_run.status == IngestionRun.Status.FAILED

    pipeline["fetch"].side_effect = None
    pipeline["fetch"].return_value = _METADATA
    run = ingest_by_doi(doi)

    assert run.status == IngestionRun.Status.SUCCESS
    assert Document.objects.filter(doi=doi).count() == 1
    assert run.document_id == failed_run.document_id
    runs = IngestionRun.objects.filter(document__doi=doi)
    assert runs.count() == 2
    failed_run.refresh_from_db()
    assert failed_run.status == IngestionRun.Status.FAILED
    assert "API timeout" in failed_run.error_message


@pytest.mark.django_db
def test_successful_doi_is_still_a_duplicate(pipeline):
    ingest_by_doi("10.1234/done")
    with pytest.raises(DuplicateDOIError):
        ingest_by_doi("10.1234/done")


@pytest.mark.django_db
def test_metadata_only_doi_is_still_a_duplicate(pipeline):
    pipeline["download"].return_value = None
    run = ingest_by_doi("10.1234/meta-only")
    assert run.success_kind == IngestionRun.SuccessKind.METADATA_ONLY
    with pytest.raises(DuplicateDOIError):
        ingest_by_doi("10.1234/meta-only")


@pytest.mark.django_db
def test_doi_in_a_different_letter_case_is_the_same_article(pipeline):
    ingest_by_doi("10.1234/CaseTest")
    with pytest.raises(DuplicateDOIError):
        ingest_by_doi("10.1234/casetest")


@pytest.mark.django_db
def test_document_without_any_run_history_is_treated_as_ingested(pipeline):
    Document.objects.create(title="Legacy", doi="10.1234/legacy")
    with pytest.raises(DuplicateDOIError):
        ingest_by_doi("10.1234/legacy")
    assert Document.objects.get(doi="10.1234/legacy").title == "Legacy"


@pytest.mark.django_db
def test_waiting_doi_is_retried(pipeline):
    doc = DocumentFactory(doi="10.1234/was-waiting")
    IngestionRunFactory(
        document=doc,
        status=IngestionRun.Status.WAITING,
        input_identifier="10.1234/was-waiting",
    )
    run = ingest_by_doi("10.1234/was-waiting")
    assert run.status == IngestionRun.Status.SUCCESS
    assert run.document_id == doc.pk


@pytest.mark.django_db
def test_covers_ae2_abandoned_running_run_is_marked_failed_and_retried(pipeline):
    doc = DocumentFactory(doi="10.1234/abandoned")
    stale = IngestionRunFactory(
        document=doc,
        status=IngestionRun.Status.RUNNING,
        stage=IngestionRun.Stage.PARSE,
        input_identifier="10.1234/abandoned",
    )

    run = ingest_by_doi("10.1234/abandoned")

    assert run.status == IngestionRun.Status.SUCCESS
    stale.refresh_from_db()
    assert stale.status == IngestionRun.Status.FAILED
    assert stale.error_stage == IngestionRun.Stage.PARSE
    assert "abandoned" in stale.error_message.lower()


@pytest.mark.django_db(transaction=True)
def test_covers_ae2_run_with_live_lock_reports_in_progress_and_starts_nothing(pipeline):
    doc = DocumentFactory(doi="10.1234/live")
    IngestionRunFactory(
        document=doc,
        status=IngestionRun.Status.RUNNING,
        input_identifier="10.1234/live",
    )
    settings = connection.settings_dict
    other = psycopg.connect(
        dbname=settings["NAME"],
        user=settings["USER"],
        password=settings["PASSWORD"],
        host=settings["HOST"],
        port=settings["PORT"],
        autocommit=True,
    )
    key = lock_key("10.1234/live")
    try:
        assert other.execute("SELECT pg_try_advisory_lock(%s)", [key]).fetchone()[0] is True
        with pytest.raises(IngestionInProgressError):
            ingest_by_doi("10.1234/live")
        assert IngestionRun.objects.filter(document=doc).count() == 1
    finally:
        other.execute("SELECT pg_advisory_unlock(%s)", [key])
        other.close()


@pytest.mark.django_db
def test_retry_leaves_no_derived_rows_from_the_failed_attempt(pipeline):
    doi = "10.1234/clean-stub"
    pipeline["embed"].side_effect = RuntimeError("embedding failed")
    with pytest.raises(RuntimeError):
        ingest_by_doi(doi)
    doc = Document.objects.get(doi=doi)
    assert DocumentChunk.objects.filter(document=doc).count() == 2
    assert ParsedArtifact.objects.filter(document=doc).count() == 1
    assert doc.source_file is not None
    assert doc.authors.count() == 1

    pipeline["embed"].side_effect = None
    run = ingest_by_doi(doi)

    doc.refresh_from_db()
    assert run.status == IngestionRun.Status.SUCCESS
    assert DocumentChunk.objects.filter(document=doc).count() == 2
    assert ParsedArtifact.objects.filter(document=doc).count() == 1
    assert SourceFile.objects.filter(doi=doi).count() == 1
    assert doc.source_file is not None
    assert doc.source_file == run.source_file
    assert doc.authors.count() == 1
    assert Author.objects.filter(full_name="Alice Smith").count() == 1


@pytest.mark.django_db
def test_retry_after_a_failure_at_the_parse_stage_ends_with_one_artifact_and_one_source_file(pipeline):
    doi = "10.1234/parse-fail"
    with patch(
        "eu_fact_force.ingestion.services.parse_source_file",
        side_effect=RuntimeError("docling crashed"),
    ):
        with pytest.raises(RuntimeError):
            ingest_by_doi(doi)
    doc = Document.objects.get(doi=doi)
    assert doc.source_file is not None
    assert not ParsedArtifact.objects.filter(document=doc).exists()

    run = ingest_by_doi(doi)

    assert run.status == IngestionRun.Status.SUCCESS
    assert ParsedArtifact.objects.filter(document=doc).count() == 1
    assert SourceFile.objects.filter(doi=doi).count() == 1


@pytest.mark.django_db
def test_retry_resets_text_source_and_licence(pipeline):
    doc = DocumentFactory(
        doi="10.1234/reset-fields",
        license="cc-by",
        text_source=Document.TextSource.PMC_XML,
    )
    IngestionRunFactory(
        document=doc,
        status=IngestionRun.Status.FAILED,
        input_identifier="10.1234/reset-fields",
    )
    pipeline["download"].return_value = None

    ingest_by_doi("10.1234/reset-fields")

    doc.refresh_from_db()
    assert doc.text_source == ""
    assert doc.license == ""


@pytest.mark.django_db
def test_web_form_shows_the_in_progress_message():
    with patch(
        "eu_fact_force.ingestion.views.ingest_by_doi",
        side_effect=IngestionInProgressError("DOI '10.1234/x' is being ingested right now."),
    ):
        response = views.ingest(RequestFactory().post("/ingestion/ingest/", {"doi": "10.1234/x"}))
    assert response.status_code == 200
    assert b"being ingested right now" in response.content


@pytest.mark.django_db
def test_a_failed_run_records_when_it_failed_so_the_cool_off_counts_from_the_failure(pipeline):
    pipeline["fetch"].side_effect = RuntimeError("API timeout")
    with pytest.raises(RuntimeError):
        ingest_by_doi("10.1234/stamped")
    run = IngestionRun.objects.get(document__doi="10.1234/stamped")
    assert run.updated_at > run.created_at


@pytest.fixture
def pdf_pipeline(pipeline, tmp_path):
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    with (
        patch("eu_fact_force.ingestion.services.extract_text_by_blocks", return_value="text"),
        patch("eu_fact_force.ingestion.services.extract_doi_from_pdf", return_value="10.1234/from-pdf") as doi,
    ):
        yield {"pdf": pdf, "doi": doi, **pipeline}


@pytest.mark.django_db
def test_ingest_by_pdf_records_a_pdf_upload_run(pdf_pipeline):
    run = ingest_by_pdf(pdf_pipeline["pdf"])
    assert run.status == IngestionRun.Status.SUCCESS
    assert run.input_type == IngestionRun.InputType.PDF_UPLOAD
    assert run.document.doi == "10.1234/from-pdf"


@pytest.mark.django_db
def test_ingest_by_pdf_twice_is_a_duplicate(pdf_pipeline):
    ingest_by_pdf(pdf_pipeline["pdf"])
    with pytest.raises(DuplicateDOIError):
        ingest_by_pdf(pdf_pipeline["pdf"])


@pytest.mark.django_db
def test_ingest_by_pdf_retries_a_failed_attempt_on_the_same_document(pdf_pipeline):
    pdf_pipeline["embed"].side_effect = RuntimeError("embedding failed")
    with pytest.raises(RuntimeError):
        ingest_by_pdf(pdf_pipeline["pdf"])
    first = Document.objects.get(doi="10.1234/from-pdf")

    pdf_pipeline["embed"].side_effect = None
    run = ingest_by_pdf(pdf_pipeline["pdf"])

    assert run.document_id == first.pk
    assert run.status == IngestionRun.Status.SUCCESS
    assert IngestionRun.objects.filter(document=first).count() == 2
    assert ParsedArtifact.objects.filter(document=first).count() == 1


@pytest.mark.django_db
def test_ingest_by_pdf_without_a_doi_raises(pdf_pipeline):
    pdf_pipeline["doi"].return_value = None
    with pytest.raises(NoDOIFoundError):
        ingest_by_pdf(pdf_pipeline["pdf"])
    assert not Document.objects.exists()


@pytest.mark.django_db
def test_a_manual_submission_leaves_an_unfinished_ejph_article_to_the_import(pipeline):
    doc = DocumentFactory(doi="10.1093/eurpub/x1", external_ids={"intake": "ejph"}, license="cc-by")
    IngestionRunFactory(document=doc, status=IngestionRun.Status.WAITING, input_identifier=doc.doi)
    with pytest.raises(DuplicateDOIError, match="EJPH seed list"):
        ingest_by_doi(doc.doi)
    doc.refresh_from_db()
    assert doc.license == "cc-by"
    assert doc.ingestion_runs.count() == 1
