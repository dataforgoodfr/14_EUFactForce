from pathlib import Path

import pytest
from defusedxml.common import DefusedXmlException

from eu_fact_force.ingestion.intake.jats import jats_to_text

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_full_article_in_order_with_headings():
    result = jats_to_text(_load("jats_full.xml"))
    assert result.has_body is True
    assert result.text.split("\n\n") == [
        "Synthetic study of widget uptake",
        "Abstract sentence one with bold text.",
        "Introduction",
        "Intro paragraph with a citation1 and x2.",
        "Methods",
        "Methods paragraph.",
        "Sampling",
        "Nested sampling paragraph.",
        "Figure 1 Caption of the synthetic figure.",
        "Table 1 Caption of the synthetic table.",
    ]


def test_references_and_table_cells_excluded():
    text = jats_to_text(_load("jats_full.xml")).text
    assert "REFERENCESECRET" not in text
    assert "CELLSECRET" not in text


def test_accepts_bytes():
    assert jats_to_text(_load("jats_full.xml").encode()).has_body is True


def test_no_abstract_converts():
    result = jats_to_text(_load("jats_no_abstract.xml"))
    assert result.has_body is True
    assert result.text.split("\n\n") == [
        "Untitled abstractless study",
        "Findings",
        "Only a body paragraph.",
    ]


def test_abstract_only_has_no_body():
    result = jats_to_text(_load("jats_abstract_only.xml"))
    assert result.has_body is False
    assert "Just an abstract." in result.text
    assert result.license == ""


def test_license_from_ali_ref_cc_by():
    assert jats_to_text(_load("jats_full.xml")).license == "cc-by"


def test_license_from_xlink_href_cc_by_nc():
    assert jats_to_text(_load("jats_no_abstract.xml")).license == "cc-by-nc"


@pytest.mark.parametrize("payload", ["", "<error>Cannot get document</error>"])
def test_empty_or_error_response(payload):
    result = jats_to_text(payload)
    assert result.has_body is False
    assert result.text == ""
    assert result.license == ""


def test_entity_expansion_rejected():
    bomb = (
        '<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY a "lol">'
        '<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]>'
        "<pmc-articleset><article><body><p>&b;</p></body></article></pmc-articleset>"
    )
    with pytest.raises(DefusedXmlException):
        jats_to_text(bomb)
