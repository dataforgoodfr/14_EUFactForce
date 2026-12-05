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
    SourceFile,
)
from eu_fact_force.ingestion.services import ingest_listed_work

FIXTURES = Path(__file__).parent / "fixtures"
JATS_FULL = (FIXTURES / "jats_full.xml").read_text()
JATS_ABSTRACT_ONLY = (FIXTURES / "jats_abstract_only.xml").read_text()
ENTITY_BOMB = (
    '<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;&a;">]>'
    "<pmc-articleset><article><body><p>&b;</p></body></article></pmc-articleset>"
)

_PARSE_RESULT = {
    "docling_output": {"pages": 1},
    "postprocessed_text": "Pdf text.",
    "parser_config": {"docling_version": "2.0"},
    "chunks": ["Pdf chunk one.", "Pdf chunk two."],
}


def _work(**overrides) -> EjphWork:
    fields = {
        "doi": "10.1093/eurpub/ckz001",
        "title": "Listed EJPH study",
        "authors": [{"name": "Alice Smith", "orcid": "0000-0001-7572-3092"}],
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
def test_listing_metadata_is_used_and_fetch_all_is_never_called(services):
    run = ingest_listed_work(_work())

    services["fetch_all"].assert_not_called()
    doc = run.document
    assert doc.title == "Listed EJPH study"
    assert doc.keywords == ["public health"]
    assert doc.authors.filter(full_name="Alice Smith", orcid="0000-0001-7572-3092").exists()
    assert run.raw_provider_payload == _work().metadata


@pytest.mark.django_db
def test_licence_falls_back_to_the_one_in_the_article_xml(services):
    run = ingest_listed_work(_work(license=""))
    assert run.document.license == "cc-by"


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
def test_a_waiting_article_is_ingested_on_the_next_attempt(services):
    services["fetch_pmc"].side_effect = SourceUnavailableError("NCBI unreachable")
    with pytest.raises(SourceUnavailableError):
        ingest_listed_work(_work())

    services["fetch_pmc"].side_effect = None
    services["fetch_pmc"].return_value = JATS_FULL
    run = ingest_listed_work(_work())

    assert run.status == IngestionRun.Status.SUCCESS
    assert Document.objects.filter(doi="10.1093/eurpub/ckz001").count() == 1
    assert IngestionRun.objects.filter(document=run.document).count() == 2


@pytest.mark.django_db
def test_without_a_pmc_copy_the_listed_pdf_is_used(services):
    run = ingest_listed_work(_work(pmcid=None))

    services["fetch_pmc"].assert_not_called()
    services["download"].assert_called_once()
    assert services["download"].call_args.args[0] == "https://example.org/article.pdf"
    assert run.success_kind == IngestionRun.SuccessKind.FULL
    assert run.document.text_source == Document.TextSource.PDF
    assert run.document.license == "cc-by"
    assert SourceFile.objects.filter(doi="10.1093/eurpub/ckz001").exists()


@pytest.mark.django_db
def test_covers_ae4_no_pmc_copy_and_no_pdf_is_metadata_only(services):
    run = ingest_listed_work(_work(pmcid=None, pdf_url=None))

    assert run.status == IngestionRun.Status.SUCCESS
    assert run.success_kind == IngestionRun.SuccessKind.METADATA_ONLY
    assert run.document.text_source == ""
    assert not DocumentChunk.objects.filter(document=run.document).exists()
    services["download"].assert_not_called()


@pytest.mark.django_db
def test_covers_ae4_a_refused_pdf_is_metadata_only(services):
    services["download"].return_value = False
    run = ingest_listed_work(_work(pmcid=None))
    assert run.success_kind == IngestionRun.SuccessKind.METADATA_ONLY


@pytest.mark.django_db
def test_unreachable_pdf_host_leaves_the_run_waiting(services):
    services["download"].side_effect = SourceUnavailableError("host unreachable")
    with pytest.raises(SourceUnavailableError):
        ingest_listed_work(_work(pmcid=None))
    run = IngestionRun.objects.get(document__doi="10.1093/eurpub/ckz001")
    assert run.status == IngestionRun.Status.WAITING


@pytest.mark.django_db
@pytest.mark.parametrize(
    "xml, reason",
    [
        (JATS_ABSTRACT_ONLY, "abstract-only record has no body"),
        (ENTITY_BOMB, "entity-expansion payload is rejected"),
        ("<pmc-articleset><article><body>", "malformed XML"),
        ("", "empty response"),
    ],
)
def test_unusable_article_text_falls_through_to_the_pdf_step(services, xml, reason):
    services["fetch_pmc"].return_value = xml
    run = ingest_listed_work(_work())
    assert run.status == IngestionRun.Status.SUCCESS, reason
    assert run.document.text_source == Document.TextSource.PDF, reason
    services["download"].assert_called_once()


@pytest.mark.django_db
def test_missing_pmc_record_falls_through_without_failing(services):
    services["fetch_pmc"].side_effect = ValueError("NCBI returned HTTP 404 for PMC123456")
    run = ingest_listed_work(_work(pdf_url=None))
    assert run.status == IngestionRun.Status.SUCCESS
    assert run.success_kind == IngestionRun.SuccessKind.METADATA_ONLY


@pytest.mark.django_db
def test_an_already_ingested_article_is_a_duplicate(services):
    from eu_fact_force.ingestion.services import DuplicateDOIError

    ingest_listed_work(_work())
    with pytest.raises(DuplicateDOIError):
        ingest_listed_work(_work())
