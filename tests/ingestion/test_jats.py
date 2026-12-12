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
















def test_entity_expansion_rejected():
    bomb = (
        '<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY a "lol">'
        '<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]>'
        "<pmc-articleset><article><body><p>&b;</p></body></article></pmc-articleset>"
    )
    with pytest.raises(DefusedXmlException):
        jats_to_text(bomb)
