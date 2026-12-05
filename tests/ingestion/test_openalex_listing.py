from datetime import date

import pytest
import requests

from eu_fact_force.ingestion.intake.errors import SourceUnavailableError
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


def test_year_window_returns_only_works_inside_newest_first():
    session = single_page(
        _work("10.1/a", "2024-02-01"),
        _work("10.1/old", "2023-12-31"),
        _work("10.1/b", "2024-11-01"),
        _work("10.1/c", "2024-06-15"),
    )
    result = list_ejph_works(*YEAR, session=session)
    assert [w.doi for w in result.works] == ["10.1/b", "10.1/c", "10.1/a"]
    assert result.works[0].publication_date == date(2024, 11, 1)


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
    assert [w.doi for w in result.works] == ["10.1/a", "10.1/b", "10.1/c", "10.1/d"]
    assert [c["params"]["page"] for c in session.calls] == [1, 2, 3]


def test_listing_never_sends_a_cursor_because_cursor_paging_needs_an_api_key(monkeypatch):
    monkeypatch.setattr("eu_fact_force.ingestion.intake.openalex_listing.PAGE_SIZE", 1)
    session = FakeSession({1: [_work("10.1/a", "2024-05-01")], 2: [_work("10.1/b", "2024-04-01")], 3: []})
    list_ejph_works(*YEAR, session=session)
    assert all("cursor" not in call["params"] for call in session.calls)


def test_listing_stops_at_the_page_number_paging_limit(monkeypatch):
    monkeypatch.setattr("eu_fact_force.ingestion.intake.openalex_listing.PAGE_SIZE", 1)
    monkeypatch.setattr("eu_fact_force.ingestion.intake.openalex_listing.MAX_RESULTS", 2)
    session = FakeSession({n: [_work(f"10.1/w{n}", "2024-05-01")] for n in range(1, 10)})
    result = list_ejph_works(*YEAR, session=session)
    assert len(result.works) == 2
    assert len(session.calls) == 2


def test_work_without_doi_is_skipped_and_counted():
    result = list_ejph_works(*YEAR, session=single_page(_work(doi=None), _work()))
    assert len(result.works) == 1
    assert result.skipped_no_doi == 1


def test_missing_pmcid_is_none_and_present_pmcid_normalised():
    session = single_page(_work("10.1/a", ids={}), _work("10.1/b"))
    by_doi = {w.doi: w for w in list_ejph_works(*YEAR, session=session).works}
    assert by_doi["10.1/a"].pmcid is None
    assert by_doi["10.1/b"].pmcid == "PMC1234567"


def test_licence_and_pdf_url_extracted():
    work = list_ejph_works(*YEAR, session=single_page(_work())).works[0]
    assert work.license == "cc-by-nc"
    assert work.pdf_url == "https://example.org/a.pdf"


def test_no_licence_is_empty_and_pdf_falls_back_to_locations():
    raw = _work(
        best_oa_location={"license": None, "pdf_url": None},
        locations=[{"pdf_url": None}, {"pdf_url": "https://example.org/b.pdf"}],
    )
    work = list_ejph_works(*YEAR, session=single_page(raw)).works[0]
    assert work.license == ""
    assert work.pdf_url == "https://example.org/b.pdf"


def test_orcid_urls_are_stripped():
    work = list_ejph_works(*YEAR, session=single_page(_work())).works[0]
    assert work.authors == [
        {"name": "Ada Lovelace", "orcid": "0000-0002-1825-0097"},
        {"name": "Bob", "orcid": None},
    ]


def test_metadata_has_pipeline_shape():
    work = list_ejph_works(*YEAR, session=single_page(_work())).works[0]
    meta = work.metadata
    assert meta["found"] is True
    assert meta["sources"] == ["OpenAlex"]
    assert meta["doi"] == "10.1093/eurpub/ckae001"
    assert meta["publication date"] == "2024-03-01"
    assert meta["status"] == "published"
    assert meta["journal"] == {"name": "OUP", "issn": "1101-1262"}
    assert meta["link"] == "https://academic.oup.com/eurpub/article/1"
    assert meta["keywords"] == ["Humans"]
    assert meta["cited articles"] == []
    assert meta["open access"] is True
    assert meta["document subtypes"] is None and meta["abstract"] is None


def test_retracted_status():
    work = list_ejph_works(
        *YEAR, session=single_page(_work(is_retracted=True))
    ).works[0]
    assert work.metadata["status"] == "retracted"


def test_request_filter_contains_issns_type_oa_and_dates(monkeypatch):
    monkeypatch.delenv("CONTACT_EMAIL", raising=False)
    session = single_page()
    list_ejph_works(date(2024, 1, 1), date(2024, 12, 31), session=session)
    params = session.calls[0]["params"]
    assert "primary_location.source.issn:1101-1262|1464-360X" in params["filter"]
    assert "type:article" in params["filter"]
    assert "is_oa:true" in params["filter"]
    assert "from_publication_date:2024-01-01" in params["filter"]
    assert "to_publication_date:2024-12-31" in params["filter"]
    assert params["per-page"] == 200
    assert params["sort"] == "publication_date:desc"
    assert session.calls[0]["timeout"] == 30


def test_mailto_absent_when_unset(monkeypatch):
    monkeypatch.delenv("CONTACT_EMAIL", raising=False)
    session = single_page()
    list_ejph_works(*YEAR, session=session)
    assert "mailto" not in session.calls[0]["params"]


def test_mailto_present_when_set(monkeypatch):
    monkeypatch.setenv("CONTACT_EMAIL", "me@example.org")
    session = single_page()
    list_ejph_works(*YEAR, session=session)
    assert session.calls[0]["params"]["mailto"] == "me@example.org"


@pytest.mark.parametrize(
    "session",
    [
        FakeSession(status=503),
        FakeSession(status=429),
        FakeSession(error=requests.Timeout()),
        FakeSession(error=requests.ConnectionError()),
    ],
)
def test_outages_raise_source_unavailable(session):
    with pytest.raises(SourceUnavailableError):
        list_ejph_works(*YEAR, session=session)


def test_other_client_error_raises_value_error():
    with pytest.raises(ValueError):
        list_ejph_works(*YEAR, session=FakeSession(status=400))


def test_closed_access_work_is_not_returned():
    closed = _work("10.1/closed", open_access={"is_oa": False})
    result = list_ejph_works(*YEAR, session=single_page(closed, _work("10.1/open")))
    assert [w.doi for w in result.works] == ["10.1/open"]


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
    assert list_ejph_works(*YEAR, session=session).works[0].pmcid == expected


def test_covers_r2_conference_abstracts_are_skipped_and_counted():
    session = single_page(
        _work("10.1093/eurpub/ckae144.263", "2024-10-10"),
        _work("10.1093/eurpub/ckae144.1", "2024-10-10"),
        _work("10.1093/eurpub/ckae052", "2024-03-01"),
    )
    result = list_ejph_works(*YEAR, session=session)
    assert [w.doi for w in result.works] == ["10.1093/eurpub/ckae052"]
    assert result.skipped_conference_abstracts == 2


def test_a_doi_with_a_dot_inside_the_name_is_not_mistaken_for_an_abstract():
    session = single_page(_work("10.1093/eurpub/ck.ae052a", "2024-03-01"))
    assert len(list_ejph_works(*YEAR, session=session).works) == 1


@pytest.mark.parametrize(
    "doi",
    ["10.1093/eurpub/13.4.299", "10.1093/eurpub/9.3.188", "10.1093/eurpub/13.2.105"],
)
def test_legacy_volume_issue_page_dois_are_real_articles_not_abstracts(doi):
    result = list_ejph_works(*YEAR, session=single_page(_work(doi, "2024-05-01")))
    assert [w.doi for w in result.works] == [doi]
    assert result.skipped_conference_abstracts == 0


def test_older_supplement_abstracts_are_skipped():
    session = single_page(_work("10.1093/eurpub/13.suppl_1.45", "2024-05-01"))
    result = list_ejph_works(*YEAR, session=session)
    assert result.works == []
    assert result.skipped_conference_abstracts == 1


def test_a_work_without_a_publication_date_is_skipped_and_counted_not_fatal():
    undated = _work("10.1/undated", "2024-05-01")
    undated["publication_date"] = None

    class OnePage(FakeSession):
        def get(self, url, params=None, timeout=None, **kwargs):
            self.calls.append({"params": dict(params)})
            return FakeResponse({"results": [undated, _work("10.1/ok", "2024-05-02")], "meta": {"count": 2}})

    result = list_ejph_works(*YEAR, session=OnePage())
    assert [w.doi for w in result.works] == ["10.1/ok"]
    assert result.skipped_no_date == 1


def test_an_unreadable_response_is_a_source_outage_not_a_crash():
    class Garbled(FakeResponse):
        def json(self):
            raise ValueError("not json")

    class Session(FakeSession):
        def get(self, url, params=None, timeout=None, **kwargs):
            return Garbled(status=200)

    with pytest.raises(SourceUnavailableError):
        list_ejph_works(*YEAR, session=Session())

