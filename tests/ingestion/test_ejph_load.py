"""Loading the fixed EJPH list: outages leave articles waiting, failures do not stop the load."""

from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest

from eu_fact_force.ingestion.intake import ejph
from eu_fact_force.ingestion.intake.errors import SourceUnavailableError
from eu_fact_force.ingestion.intake.openalex_listing import EjphWork
from eu_fact_force.ingestion.models import Document, IngestionRun
from eu_fact_force.ingestion.services import IngestionInProgressError
from tests.factories import DocumentChunkFactory, DocumentFactory, IngestionRunFactory

JATS_FULL = (Path(__file__).parent / "fixtures" / "jats_full.xml").read_text()


def _work(n: int) -> EjphWork:
    return EjphWork(
        doi=f"10.1093/eurpub/w2025-{n}",
        publication_date=date(2025, 6, n),
        pmcid=f"PMC{1000 + n}",
        license="cc-by",
        pdf_url=None,
        metadata={"found": True, "title": f"Article {n}", "authors": [], "keywords": []},
    )


def _rows(works):
    return [{"doi": w.doi, "year": "2025"} for w in works]


@pytest.fixture
def network():
    """Offline stand-ins for the OpenAlex listing, NCBI and the embedding step."""
    works: list[EjphWork] = []
    with (
        patch.object(ejph, "list_ejph_works", side_effect=lambda start, end: works),
        patch("eu_fact_force.ingestion.services.fetch_pmc_article", return_value=JATS_FULL) as pmc,
        patch("eu_fact_force.ingestion.services.add_embeddings"),
    ):
        yield works, pmc


@pytest.mark.django_db
def test_an_unreachable_source_leaves_articles_waiting_and_the_next_load_ingests_them(network):
    works, pmc = network
    works.extend(_work(n) for n in (1, 2, 3))
    unreachable = {"PMC1002"}

    def fetch(pmcid):
        if pmcid in unreachable:
            raise SourceUnavailableError("NCBI unreachable")
        return JATS_FULL

    pmc.side_effect = fetch
    first = ejph.load_listed_dois(_rows(works))

    assert first.waiting == 1 and first.full_text == 2 and first.failed == 0
    waiting = IngestionRun.objects.get(document__doi="10.1093/eurpub/w2025-2")
    assert waiting.status == IngestionRun.Status.WAITING

    unreachable.clear()
    second = ejph.load_listed_dois(_rows(works))

    assert second.full_text == 1 and second.waiting == 0
    assert not IngestionRun.objects.filter(status=IngestionRun.Status.FAILED).exists()


@pytest.mark.django_db
def test_a_source_outage_ends_the_load_after_a_few_articles_not_hundreds(network):
    works, pmc = network
    works.extend(_work(n) for n in range(1, 13))
    pmc.side_effect = SourceUnavailableError("NCBI unreachable")

    report = ejph.load_listed_dois(_rows(works))

    assert report.source_unavailable is True
    assert report.waiting == ejph.OUTAGE_BREAKER
    assert pmc.call_count == ejph.OUTAGE_BREAKER


@pytest.mark.django_db
def test_a_failing_article_is_counted_and_does_not_stop_the_load(network):
    works, _ = network
    works.extend(_work(n) for n in (1, 2))
    real = ejph.ingest_listed_work

    def flaky(work):
        if work.doi.endswith("-2"):
            raise RuntimeError("boom")
        return real(work)

    with patch.object(ejph, "ingest_listed_work", side_effect=flaky):
        report = ejph.load_listed_dois(_rows(works))

    assert report.failed == 1 and report.full_text == 1


@pytest.mark.django_db
def test_an_article_another_process_is_ingesting_is_counted_not_failed(network):
    works, _ = network
    works.append(_work(1))
    with patch.object(ejph, "ingest_listed_work", side_effect=IngestionInProgressError("busy")):
        report = ejph.load_listed_dois(_rows(works))

    assert report.in_progress == 1 and report.failed == 0


@pytest.mark.django_db
def test_articles_can_be_listed_and_removed_by_licence():
    from eu_fact_force.ingestion.admin import DocumentAdmin
    from eu_fact_force.ingestion.models import DocumentChunk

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
