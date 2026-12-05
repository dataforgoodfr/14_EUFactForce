from unittest.mock import MagicMock

import pytest
import requests

from eu_fact_force.ingestion.intake.errors import SourceUnavailableError
from eu_fact_force.ingestion.intake.open_access_pdf import download_open_access_pdf

URL = "https://example.org/paper.pdf"


def _session(status=200, content=b"%PDF-1.7 body", exc=None):
    session = MagicMock()
    if exc:
        session.get.side_effect = exc
    else:
        session.get.return_value = MagicMock(status_code=status, content=content)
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
