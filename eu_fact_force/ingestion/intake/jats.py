"""Convert NCBI PubMed Central JATS XML into paragraph text for chunking."""

import re
from typing import NamedTuple
from xml.etree.ElementTree import Element

from defusedxml import ElementTree

_CC_LICENSE = re.compile(
    r"creativecommons\.org/(?:licenses|publicdomain)/([a-z\-]+)", re.I
)
_SKIPPED = {"ref-list", "table", "table-wrap-foot", "back"}


class JatsText(NamedTuple):
    text: str
    has_body: bool
    license: str


def _local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _flat(element: Element) -> str:
    return re.sub(r"\s+", " ", "".join(element.itertext())).strip()


def _find(root: Element, name: str) -> Element | None:
    return next((e for e in root.iter() if _local(e.tag) == name), None)


def _license(root: Element) -> str:
    for element in root.iter():
        if _local(element.tag) != "license":
            continue
        candidates = [
            element.get("{http://www.w3.org/1999/xlink}href", ""),
            element.get("license-type", ""),
            *(
                _flat(child)
                for child in element.iter()
                if _local(child.tag) == "license_ref"
            ),
        ]
        for candidate in candidates:
            match = _CC_LICENSE.search(candidate)
            if match:
                return f"cc-{match.group(1).lower()}"
    return ""


def _blocks(element: Element, out: list[str]) -> None:
    name = _local(element.tag)
    if name in _SKIPPED:
        return
    if name in ("title", "p", "caption"):
        text = _flat(element)
        if text:
            out.append(text)
        return
    if name in ("fig", "table-wrap"):
        label = next((_flat(c) for c in element if _local(c.tag) == "label"), "")
        caption = next((c for c in element if _local(c.tag) == "caption"), None)
        text = _flat(caption) if caption is not None else ""
        if text:
            out.append(f"{label} {text}".strip())
        return
    for child in element:
        _blocks(child, out)


def _captions(element: Element, out: list[str]) -> None:
    for child in element.iter():
        if _local(child.tag) in ("fig", "table-wrap"):
            _blocks(child, out)


def jats_to_text(xml: str | bytes) -> JatsText:
    if isinstance(xml, str):
        xml = xml.encode("utf-8")
    if not xml.strip():
        return JatsText("", False, "")
    root = ElementTree.fromstring(xml)
    article = _find(root, "article")
    if article is None:
        return JatsText("", False, "")

    parts: list[str] = []
    title = _find(article, "article-title")
    if title is not None and _flat(title):
        parts.append(_flat(title))
    abstract = _find(article, "abstract")
    if abstract is not None:
        _blocks(abstract, parts)

    body = _find(article, "body")
    body_parts: list[str] = []
    if body is not None:
        _blocks_without_floats(body, body_parts)
    parts.extend(body_parts)
    if body is not None:
        _captions(body, parts)

    return JatsText("\n\n".join(parts), bool(body_parts), _license(article))


def _blocks_without_floats(element: Element, out: list[str]) -> None:
    for child in element:
        if _local(child.tag) in ("fig", "table-wrap"):
            continue
        name = _local(child.tag)
        if name in _SKIPPED:
            continue
        if name in ("title", "p"):
            _blocks(child, out)
        else:
            _blocks_without_floats(child, out)
