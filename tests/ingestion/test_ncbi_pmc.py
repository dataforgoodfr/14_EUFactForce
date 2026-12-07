from unittest.mock import MagicMock

import pytest
import requests

from eu_fact_force.ingestion.intake import ncbi_pmc
from eu_fact_force.ingestion.intake.errors import SourceUnavailableError
from eu_fact_force.ingestion.intake.ncbi_pmc import fetch_pmc_article


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(ncbi_pmc, "_last_request", 0.0)
    monkeypatch.setattr(ncbi_pmc, "_sleep", lambda _s: None)
    monkeypatch.delenv("CONTACT_EMAIL", raising=False)


def _session(status=200, text="<xml/>", exc=None):
    session = MagicMock()
    if exc:
        session.get.side_effect = exc
    else:
        session.get.return_value = MagicMock(status_code=status, text=text)
    return session


def test_params_include_tool_and_omit_email():
    session = _session()
    assert fetch_pmc_article("PMC123", session=session) == "<xml/>"
    args, kwargs = session.get.call_args
    assert args[0].startswith(
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
    )
    assert kwargs["params"] == {
        "db": "pmc",
        "id": "123",
        "retmode": "xml",
        "tool": "eu-fact-force",
    }
    assert kwargs["timeout"] == 30
    assert "headers" not in kwargs


def test_email_sent_when_configured(monkeypatch):
    monkeypatch.setenv("CONTACT_EMAIL", "team@example.org")
    session = _session()
    fetch_pmc_article("123", session=session)
    assert session.get.call_args.kwargs["params"]["email"] == "team@example.org"


@pytest.mark.parametrize("pmcid", ["PMC123", "123", "pmc123"])
def test_accepts_prefixed_and_bare_ids(pmcid):
    session = _session()
    fetch_pmc_article(pmcid, session=session)
    assert session.get.call_args.kwargs["params"]["id"] == "123"


@pytest.mark.parametrize(
    "session",
    [
        _session(status=503),
        _session(status=429),
        _session(exc=requests.Timeout()),
        _session(exc=requests.ConnectionError()),
    ],
)
def test_outages_raise_source_unavailable(session):
    with pytest.raises(SourceUnavailableError):
        fetch_pmc_article("1", session=session)


def test_404_raises_value_error():
    with pytest.raises(ValueError, match="404"):
        fetch_pmc_article("1", session=_session(status=404))


def test_consecutive_calls_are_spaced(monkeypatch):
    sleeps: list[float] = []
    clock = [100.0]
    monkeypatch.setattr(ncbi_pmc, "_sleep", sleeps.append)
    monkeypatch.setattr(ncbi_pmc.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(ncbi_pmc, "_last_request", 0.0)
    session = _session()
    fetch_pmc_article("1", session=session)
    fetch_pmc_article("2", session=session)
    assert len(sleeps) == 1
    assert sleeps[0] == pytest.approx(0.35)


def test_a_response_cut_halfway_counts_as_unavailable():
    class Cut:
        def get(self, *args, **kwargs):
            raise requests.exceptions.ChunkedEncodingError("cut")

    with pytest.raises(SourceUnavailableError):
        fetch_pmc_article("PMC1", session=Cut())
