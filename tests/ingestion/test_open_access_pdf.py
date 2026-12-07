from unittest.mock import MagicMock, patch

import pytest
import requests

from eu_fact_force.ingestion.intake.errors import SourceUnavailableError
from eu_fact_force.ingestion.intake.open_access_pdf import download_open_access_pdf

URL = "https://example.org/paper.pdf"


@pytest.fixture(autouse=True)
def dns():
    """example.org resolves to a public address; IP literals resolve to themselves."""

    def resolve(host, port, **kwargs):
        return [(None, None, None, "", ("93.184.216.34" if host == "example.org" else host, port))]

    with patch("eu_fact_force.ingestion.intake.open_access_pdf.socket.getaddrinfo", side_effect=resolve):
        yield


def _response(status=200, content=b"%PDF-1.7 body", location=None):
    response = MagicMock(status_code=status, headers={"Location": location})
    response.iter_content.return_value = [content]
    return response


def _session(status=200, content=b"%PDF-1.7 body", exc=None):
    session = MagicMock()
    if exc:
        session.get.side_effect = exc
    else:
        session.get.return_value = _response(status, content)
    return session


def test_valid_pdf_written(tmp_path):
    out = tmp_path / "a.pdf"
    session = _session()
    assert download_open_access_pdf(URL, out, session=session) is True
    assert out.read_bytes() == b"%PDF-1.7 body"
    assert session.get.call_count == 1
    assert session.get.call_args.args[0] == URL


@pytest.mark.parametrize("status", [403, 404, 410])
def test_client_errors_return_false(tmp_path, status):
    out = tmp_path / "a.pdf"
    assert download_open_access_pdf(URL, out, session=_session(status=status)) is False
    assert not out.exists()


def test_non_pdf_body_returns_false(tmp_path):
    out = tmp_path / "a.pdf"
    session = _session(content=b"<html>paywall</html>")
    assert download_open_access_pdf(URL, out, session=session) is False
    assert not out.exists()


@pytest.mark.parametrize(
    "session",
    [
        _session(status=503),
        _session(status=429),
        _session(exc=requests.Timeout()),
        _session(exc=requests.ConnectionError()),
    ],
)
def test_outages_raise_source_unavailable(tmp_path, session):
    with pytest.raises(SourceUnavailableError):
        download_open_access_pdf(URL, tmp_path / "a.pdf", session=session)


def test_no_spoofed_headers(tmp_path):
    session = _session()
    download_open_access_pdf(URL, tmp_path / "a.pdf", session=session)
    kwargs = session.get.call_args.kwargs
    assert "headers" not in kwargs
    assert kwargs["timeout"] == 30


@pytest.mark.parametrize("url", ["http://example.org/a.pdf", "https://127.0.0.1/a.pdf", "https://10.0.0.5/a.pdf"])
def test_only_public_https_addresses_are_fetched(tmp_path, url):
    session = _session()
    assert download_open_access_pdf(url, tmp_path / "a.pdf", session=session) is False
    session.get.assert_not_called()


def test_a_redirect_into_the_private_network_is_refused(tmp_path):
    session = MagicMock()
    session.get.return_value = _response(302, location="https://169.254.169.254/secret")
    assert download_open_access_pdf(URL, tmp_path / "a.pdf", session=session) is False
    assert session.get.call_count == 1


def test_an_oversized_file_is_dropped(tmp_path, monkeypatch):
    monkeypatch.setattr("eu_fact_force.ingestion.intake.open_access_pdf.MAX_BYTES", 5)
    out = tmp_path / "a.pdf"
    assert download_open_access_pdf(URL, out, session=_session()) is False
    assert not out.exists()
