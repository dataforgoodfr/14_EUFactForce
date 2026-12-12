"""Ingesting an article from an OpenAlex listing: structured text, PDF fallback, metadata-only."""

from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest

from eu_fact_force.ingestion.intake.errors import SourceUnavailableError
from eu_fact_force.ingestion.intake.openalex_listing import EjphWork
from eu_fact_force.ingestion.models import (
    Document,
    DocumentChunk,
    IngestionRun,
    ParsedArtifact,
)
from eu_fact_force.ingestion.services import ingest_listed_work

FIXTURES = Path(__file__).parent / "fixtures"
JATS_FULL = (FIXTURES / "jats_full.xml").read_text()
_PARSE_RESULT = {
    "docling_output": {"pages": 1},
    "postprocessed_text": "Pdf text.",
    "parser_config": {"docling_version": "2.0"},
    "chunks": ["Pdf chunk one.", "Pdf chunk two."],
}


def _work(**overrides) -> EjphWork:
    fields = {
        "doi": "10.1093/eurpub/ckz001",
        "publication_date": date(2025, 3, 14),
        "pmcid": "PMC123456",
        "license": "cc-by",
        "pdf_url": "https://example.org/article.pdf",
        "metadata": {
            "found": True,
            "title": "Listed EJPH study",
            "authors": [{"name": "Alice Smith", "orcid": "0000-0001-7572-3092"}],
            "keywords": ["public health"],
        },
    }
    fields.update(overrides)
    return EjphWork(**fields)


@pytest.fixture
def services():
    """Patch every external dependency of the listed pipeline; yield the mocks."""
    with (
        patch("eu_fact_force.ingestion.services.fetch_all") as fetch_all,
        patch("eu_fact_force.ingestion.services.fetch_pmc_article", return_value=JATS_FULL) as fetch_pmc,
        patch("eu_fact_force.ingestion.services.download_open_access_pdf", return_value=True) as download,
        patch(
            "eu_fact_force.ingestion.models.save_file_to_s3",
            side_effect=lambda p: f"ingestion/sources/{Path(p).name}",
        ),
        patch("eu_fact_force.ingestion.services.parse_source_file", return_value=_PARSE_RESULT),
        patch("eu_fact_force.ingestion.services.add_embeddings") as embed,
    ):
        yield {"fetch_all": fetch_all, "fetch_pmc": fetch_pmc, "download": download, "embed": embed}


@pytest.mark.django_db
def test_structured_text_is_chunked_embedded_and_recorded(services):
    run = ingest_listed_work(_work())

    assert run.status == IngestionRun.Status.SUCCESS
    assert run.success_kind == IngestionRun.SuccessKind.FULL
    doc = run.document
    assert doc.text_source == Document.TextSource.PMC_XML
    assert doc.license == "cc-by"
    assert doc.publication_date == date(2025, 3, 14)
    assert doc.source_file is None
    artifact = ParsedArtifact.objects.get(document=doc)
    assert artifact.docling_output is None
    assert artifact.parser_config["pmcid"] == "PMC123456"
    assert "Abstract sentence one" in artifact.postprocessed_text
    assert DocumentChunk.objects.filter(document=doc).count() >= 1
    services["embed"].assert_called_once()
    services["fetch_pmc"].assert_called_once_with("PMC123456")






@pytest.mark.django_db
def test_covers_ae3_unreachable_ncbi_leaves_the_run_waiting_not_failed(services):
    services["fetch_pmc"].side_effect = SourceUnavailableError("NCBI returned HTTP 503")

    with pytest.raises(SourceUnavailableError):
        ingest_listed_work(_work())

    run = IngestionRun.objects.get(document__doi="10.1093/eurpub/ckz001")
    assert run.status == IngestionRun.Status.WAITING
    assert "503" in run.error_message
    assert Document.objects.filter(doi="10.1093/eurpub/ckz001").exists()






@pytest.mark.django_db
def test_covers_ae4_no_pmc_copy_and_no_pdf_is_metadata_only(services):
    run = ingest_listed_work(_work(pmcid=None, pdf_url=None))

    assert run.status == IngestionRun.Status.SUCCESS
    assert run.success_kind == IngestionRun.SuccessKind.METADATA_ONLY
    assert run.document.text_source == ""
    assert not DocumentChunk.objects.filter(document=run.document).exists()
    services["download"].assert_not_called()










