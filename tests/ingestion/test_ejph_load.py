"""Loading the fixed EJPH list: outages leave articles waiting, failures do not stop the load."""

from datetime import date
from pathlib import Path
from unittest.mock import patch

import pytest

from eu_fact_force.ingestion.intake import ejph
from eu_fact_force.ingestion.intake.errors import SourceUnavailableError
from eu_fact_force.ingestion.intake.openalex_listing import EjphWork
from eu_fact_force.ingestion.models import IngestionRun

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








