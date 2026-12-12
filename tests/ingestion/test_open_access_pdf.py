from unittest.mock import MagicMock, patch

import pytest

from eu_fact_force.ingestion.intake.open_access_pdf import download_open_access_pdf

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












@pytest.mark.parametrize("url", ["http://example.org/a.pdf", "https://127.0.0.1/a.pdf", "https://10.0.0.5/a.pdf"])
def test_only_public_https_addresses_are_fetched(tmp_path, url):
    session = _session()
    assert download_open_access_pdf(url, tmp_path / "a.pdf", session=session) is False
    session.get.assert_not_called()




