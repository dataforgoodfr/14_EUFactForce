from datetime import date

import pytest
import requests

from eu_fact_force.ingestion.intake.openalex_listing import list_ejph_works


def _work(doi="10.1093/eurpub/ckae001", pub="2024-03-01", **overrides):
    work = {
        "id": "https://openalex.org/W1",
        "doi": f"https://doi.org/{doi}" if doi else None,
        "title": "A study",
        "publication_date": pub,
        "type": "article",
        "is_retracted": False,
        "cited_by_count": 3,
        "language": "en",
        "mesh": [{"descriptor_name": "Humans"}, {"descriptor_name": "Humans"}],
        "authorships": [
            {
                "raw_author_name": "Ada Lovelace",
                "author": {"orcid": "https://orcid.org/0000-0002-1825-0097"},
            },
            {"raw_author_name": "Bob", "author": {}},
        ],
        "ids": {"pmcid": "https://www.ncbi.nlm.nih.gov/pmc/articles/1234567"},
        "open_access": {"is_oa": True},
        "primary_location": {
            "landing_page_url": "https://academic.oup.com/eurpub/article/1",
            "source": {"host_organization_name": "OUP", "issn_l": "1101-1262"},
        },
        "best_oa_location": {
            "license": "CC-BY-NC",
            "pdf_url": "https://example.org/a.pdf",
        },
        "locations": [],
    }
    work.update(overrides)
    return work


class FakeResponse:
    def __init__(self, payload=None, status=200):
        self._payload = payload
        self.status_code = status

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))


class FakeSession:
    """Serves hand-written pages keyed by page number; honours the date filter like OpenAlex."""

    def __init__(self, pages=None, error=None, status=200):
        self.pages = pages or {}
        self.error = error
        self.status = status
        self.calls = []

    def get(self, url, params=None, timeout=None, **kwargs):
        self.calls.append({"url": url, "params": dict(params), "timeout": timeout})
        if self.error:
            raise self.error
        if self.status != 200:
            return FakeResponse(status=self.status)
        results = self.pages.get(params["page"], [])
        flt = dict(p.split(":", 1) for p in params["filter"].split(","))
        start = flt["from_publication_date"]
        end = flt["to_publication_date"]
        kept = [w for w in results if start <= w["publication_date"] <= end]
        return FakeResponse({"results": kept, "meta": {"count": len(kept)}})


def single_page(*works):
    return FakeSession({1: list(works)})


YEAR = (date(2024, 1, 1), date(2024, 12, 31))




def test_multi_page_result_is_consumed_by_page_number_without_repeats(monkeypatch):
    monkeypatch.setattr("eu_fact_force.ingestion.intake.openalex_listing.PAGE_SIZE", 2)
    session = FakeSession(
        {
            1: [_work("10.1/a", "2024-05-01"), _work("10.1/b", "2024-04-01")],
            2: [_work("10.1/b", "2024-04-01"), _work("10.1/c", "2024-03-01")],
            3: [_work("10.1/d", "2024-02-01")],
        }
    )
    result = list_ejph_works(*YEAR, session=session)
    assert [w.doi for w in result] == ["10.1/a", "10.1/b", "10.1/c", "10.1/d"]
    assert [c["params"]["page"] for c in session.calls] == [1, 2, 3]






























@pytest.mark.parametrize(
    "value, expected",
    [
        ("https://www.ncbi.nlm.nih.gov/pmc/articles/11967861", "PMC11967861"),
        ("https://www.ncbi.nlm.nih.gov/pmc/articles/PMC11967861", "PMC11967861"),
        ("https://www.ncbi.nlm.nih.gov/pmc/articles/PMC11967861/", "PMC11967861"),
        ("PMC42", "PMC42"),
        ("", None),
        ("https://www.ncbi.nlm.nih.gov/pmc/", None),
    ],
)
def test_pmcid_is_read_from_the_shape_openalex_actually_returns(value, expected):
    session = single_page(_work("10.1/x", ids={"pmcid": value} if value else {}))
    assert list_ejph_works(*YEAR, session=session)[0].pmcid == expected


def test_covers_r2_conference_abstracts_are_skipped():
    session = single_page(
        _work("10.1093/eurpub/ckae144.263", "2024-10-10"),
        _work("10.1093/eurpub/ckae144.1", "2024-10-10"),
        _work("10.1093/eurpub/ckae052", "2024-03-01"),
    )
    result = list_ejph_works(*YEAR, session=session)
    assert [w.doi for w in result] == ["10.1093/eurpub/ckae052"]













