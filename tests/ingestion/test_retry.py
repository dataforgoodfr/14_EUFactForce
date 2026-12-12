"""Retry-safe ingestion: a failed or abandoned DOI is retried, a successful one is a duplicate."""

from pathlib import Path
from unittest.mock import patch

import pytest

from eu_fact_force.ingestion.models import (
    Document,
    IngestionRun,
)
from eu_fact_force.ingestion.services import (
    DuplicateDOIError,
    ingest_by_doi,
)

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
























@pytest.fixture
def pdf_pipeline(pipeline, tmp_path):
    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")
    with (
        patch("eu_fact_force.ingestion.services.extract_text_by_blocks", return_value="text"),
        patch("eu_fact_force.ingestion.services.extract_doi_from_pdf", return_value="10.1234/from-pdf") as doi,
    ):
        yield {"pdf": pdf, "doi": doi, **pipeline}










