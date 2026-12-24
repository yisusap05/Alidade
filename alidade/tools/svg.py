from __future__ import annotations

import re
import tempfile
from pathlib import Path

from ..processes import ConversionError

_RULER = re.compile(r"([^{}]+)\{([^{}]*)\}")
_HARD = re.compile(rb"<(?:\w+:)?(?:linearGradient|radialGradient|filter|mask|clipPath|pattern|foreignObject)\b")
_SELECTOR = re.compile(r"(\*|[\w-]+)?((?:[.#][\w-]+)*)")


def _rules(css: str) -> list[tuple[int, int, str, frozenset[str], str]]:
    css = re.sub(r"/\*.*?\*/|<!--|-->", "", css, flags=re.S)
    css = re.sub(r"@[\w-]+[^{};]*(?:;|\{(?:[^{}]*\{[^{}]*\})*[^{}]*\})", "", css)
    rules = []
    for order, (selectors, body) in enumerate(_RULER.findall(css)):
        for selector in selectors.split(","):
            parts = _SELECTOR.fullmatch(selector.strip())
            if not parts or not parts[0]:
                continue
            marks = re.findall(r"[.#][\w-]+", parts[2])
            label = "" if parts[1] in (None, "*") else parts[1]
            weight = sum(100 if m[0] == "#" else 10 for m in marks) + bool(label)
            rules.append((weight, order, label, frozenset(marks), body))
    return sorted(rules, key=lambda r: r[:2])


def _declarations(text: str) -> dict[str, str]:
    pairs = (d.partition(":") for d in re.split(r";(?![^(]*\))", text))
    return {n.strip().lower(): v.replace("!important", "").strip() for n, _, v in pairs if v.strip()}


def without_sheets(content: bytes) -> bytes:
    if b"<style" not in content and b":style" not in content:
        return content
    from lxml import etree

    try:
        root = etree.fromstring(content, etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True))
    except etree.XMLSyntaxError:
        return content
    sheets = [e for e in root.iter(etree.Element) if etree.QName(e).localname == "style"]
    rules = _rules("\n".join("".join(h.itertext()) for h in sheets))
    for sheet in sheets:
        sheet.getparent().remove(sheet)
    for element in root.iter(etree.Element):
        marks = {f".{c}" for c in element.get("class", "").split()} | {f"#{element.get('id')}"}
        name = etree.QName(element).localname
        style_text: dict[str, str] = {}
        for _, _, label, asks, body in rules:
            if label in ("", name) and asks <= marks:
                style_text |= _declarations(body)
        if style_text:
            style_text |= _declarations(element.get("style", ""))
            element.set("style", ";".join(f"{n}:{v}" for n, v in style_text.items()))
    return etree.tostring(root, xml_declaration=True, encoding="utf-8")


def open_item(path: Path):
    import pymupdf

    try:
        content = path.read_bytes()
        document = pymupdf.open(stream=without_sheets(content), filetype="svg")
        sheet = document[0].rect
    except (OSError, RuntimeError, ValueError) as e:
        raise ConversionError(f"Couldn't read {path.name}: it's damaged or isn't an SVG.") from e
    if not _HARD.search(content) or sheet.is_empty:
        return document
    from .pdf import print_with_edge

    with tempfile.TemporaryDirectory(prefix="alidade-svg-", ignore_cleanup_errors=True) as tmp:
        (Path(tmp) / "drawing.svg").write_bytes(content)
        page, output = Path(tmp) / "page.html", Path(tmp) / "drawing.pdf"
        width, height = f"{sheet.width:.3f}pt", f"{sheet.height:.3f}pt"
        page.write_text(
            f"<!doctype html><style>@page{{size:{width} {height};margin:0}}body{{margin:0}}"
            f"img{{display:block;width:{width};height:{height}}}</style><img src=drawing.svg>", encoding="utf-8")
        if not print_with_edge(page, output):
            return document
        faithful = pymupdf.open(stream=output.read_bytes(), filetype="pdf")
    document.close()
    faithful.select([0])
    return faithful
