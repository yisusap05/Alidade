from __future__ import annotations

import datetime as dt
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from ..processes import Cancelled, ConversionError, current_task

_NUM = r"(?<![\w.,/-])-?\d{1,3}(?:[.,' ]\d{3})+(?:[.,]\d{1,2})?(?![\w/])|(?<![\w.,/-])-?\d+[.,]\d{2}(?![\w/]|[.,]\d)"
_TAX = r"i\.?v\.?a\.?|i\.?g\.?i\.?c\.?|i\.?g\.?v\.?|itbis|isv|vat|t\.?v\.?a\.?|gst|sales tax|tax|impuestos?|cuota"
_MONTHS = {m: n for n, game in enumerate((
    "enero ene january jan janeiro", "febrero feb february fevereiro", "marzo mar march marco", "abril abr april apr",
    "mayo may maio", "junio jun june junho", "julio jul july julho", "agosto ago august aug", "septiembre sep sept setiembre september setembro",
    "octubre oct october outubro", "noviembre nov november novembro", "diciembre dic december dec dezembro"), 1) for m in game.split()}
_FISCAL = re.compile(
    r"(?:\b(?:n\.?i\.?f|c\.?i\.?f|r\.?n\.?c|r\.?f\.?c|r\.?u\.?c|r\.?u\.?t|n\.?i\.?t|cuit|c\.?n\.?p\.?j|vat(?: (?:no|number|id))?|tax id)\b\.?"
    r"(?:/[a-z.]+)?(?: ?(?:n[ºo°.]*|num(?:ero)?))? ?[:#.]? ?)([a-z]{0,4}[- ]?\d[\w.\-/]{5,17}\w)", re.IGNORECASE)
_COMPANY = re.compile(r"\b(?:s\.? ?l\.? ?u?\.?|s\.? ?a\.? ?u?\.?|s\.? ?r\.? ?l\.?|s\.? ?a\.? ?s\.?|s\.? ?a\.? de c\.? ?v\.?|e\.? ?i\.? ?r\.? ?l\.?|"
                       r"ltda\.?|inc\.?|llc|ltd\.?|gmbh|corp\.?|s\.? ?coop\.?|b\.?v\.?|limited)(?=$|[\s,;)\-])", re.IGNORECASE)
_CURRENCIES = (("EUR", r"€|\beur(?:os?)?\b"), ("DOP", r"rd ?\$|\bdop\b"), ("MXN", r"\bmxn\b|\bmx ?\$"), ("COP", r"\bcop\b"), ("ARS", r"\bars\b"),
            ("PEN", r"\bs/\.?|\bpen\b"), ("CLP", r"\bclp\b"), ("GBP", r"£|\bgbp\b"), ("BRL", r"r\$|\bbrl\b"), ("USD", r"us ?\$|\busd\b|\$"))


@dataclass
class Invoice:
    file: Path
    date_text: dt.date | None = None
    number: str = ""
    vendor: str = ""
    fiscal: str = ""
    base: float | None = None
    tax: float | None = None
    total: float | None = None
    currency: str = ""
    review: list[str] = field(default_factory=list)


def _plan(text: str) -> str:
    return "".join((unicodedata.normalize("NFD", c)[0] if len(c.lower()) == 1 else c).lower() for c in text)


def money(text: str) -> float:
    cleaned = re.sub(r"[' \u00a0]", "", text)
    last = max(cleaned.rfind("."), cleaned.rfind(","))
    if last >= 0 and len(cleaned) - last - 1 != 3:
        integer, decimal = cleaned[:last], cleaned[last + 1 :]
    else:
        integer, decimal = cleaned, ""
    return float(re.sub(r"[.,]", "", integer) + "." + (decimal or "0"))


def _normal(text: str, read_so_far: bool) -> str:
    text = re.sub("[\u00ad\u2010-\u2015\u2212]", "-", text).replace("\u00a0", " ")
    if read_so_far:
        text = re.sub(r"(?<=\d) (?=[.,][\doO]{2})", "", text)
        text = re.sub(r"(?<![^\W\d_])[\doOlI]+(?:[.,][\doOlI]+)+(?![^\W\d_])", lambda m: m[0].translate(str.maketrans("oOlI", "0011")), text)
    return text


def _text_lines(path: Path) -> tuple[list[tuple[str, float, float]], bool]:
    pages: list[tuple[float, list[tuple[str, float, float, float, float]]]] = []
    if path.suffix.lower() == ".pdf":
        from .pdf import _open_pdf

        with _open_pdf(path) as document:
            for page in document:
                page.remove_rotation()
                pages.append((page.rect.height, [(w[4], *w[:4]) for w in page.get_text("words")]))
    read_so_far = not any(p for _, p in pages)
    if read_so_far:
        from .text import recognize

        pages = []
        for page in recognize(path):
            words = [p for text_line in page for p in text_line]
            pages.append((max((p[4] for p in words), default=1), words))
    output = []
    for height, words in pages:
        rows: list[list] = []
        for p in sorted(words, key=lambda p: (p[2] + p[4]) / 2):
            middle, letter = (p[2] + p[4]) / 2, p[4] - p[2]
            if rows and abs(rows[-1][0] - middle) < letter * 0.45:
                rows[-1][1].append(p)
            else:
                rows.append([middle, [p]])
        for middle, row in rows:
            row.sort(key=lambda p: p[1])
            chunks, previous = "", None
            for p in row:
                if previous is not None:
                    chunks += "   " if p[1] - previous[3] > 1.5 * (p[4] - p[2]) else " "
                chunks += p[0]
                previous = p
            output.append((_normal(chunks, read_so_far), max(p[4] - p[2] for p in row), middle / height if height else 0))
    return output, read_so_far


def _date_text(texts: list[str]) -> dt.date | None:
    patterns = (
        (r"\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b", "amd"),
        (r"\b(\d{1,2})[-/. ](\d{1,2})[-/. ](\d{4}|\d{2})\b", "dma"),
        (r"\b(\d{1,2})(?: de|[-. /])? ?([a-z]{3,10})\.?(?: del?|[-. /,])? ?(\d{4}|\d{2})\b", "dta"),
        (r"\b([a-z]{3,10})\.? (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})\b", "tda"),
    )
    candidate_ones = []
    for n, text in enumerate(texts):
        for pattern, order in patterns:
            for m in re.finditer(pattern, text):
                v = dict(zip(order, m.groups()))
                month = _MONTHS.get(v["t"]) if "t" in v else int(v["m"])
                if not month:
                    continue
                day, year = int(v["d"]), int(v["a"])
                year += 2000 if year < 100 else 0
                if month > 12 >= day:
                    day, month = month, day
                try:
                    date_text = dt.date(year, month, day)
                except ValueError:
                    continue
                if not dt.date(1995, 1, 1) <= date_text <= dt.date.today() + dt.timedelta(days=400):
                    continue
                before = text[max(0, m.start() - 40) : m.start()] or (texts[n - 1] if n else "")
                if m.start() < 25 and n:
                    before = f"{texts[n - 1]} {before}"
                points = 3 if re.search(r"emision|factura|invoice|expedi", before) else 2 if re.search(r"fecha|date|data", before) else 1
                if re.search(r"venc|due|valid|entrega|pedido|periodo|desde|hasta|nacim", text[max(0, m.start() - 30) : m.start()]):
                    points = 0
                candidate_ones.append((-points, n, date_text))
    return min(candidate_ones)[2] if candidate_ones else None


def _values(text: str) -> list[float]:
    text = re.sub(r"\d+(?:[.,]\d+)? ?%", " ", text)
    return [money(m[0]) for m in re.finditer(_NUM, text)]


def _next_to(texts: list[str], pattern: str, avoid: str = "") -> list[tuple[int, float]]:
    located_files = []
    for n, text in enumerate(texts):
        for m in re.finditer(pattern, text):
            if avoid and re.search(avoid, text[max(0, m.start() - 14) : m.end() + 12]):
                continue
            values = _values(text[m.end() :])
            if values:
                located_files.append((n, values[-1]))
            elif not _values(text) and n + 1 < len(texts) and (bottom := _values(texts[n + 1])):
                labels = [t for t in re.split(r"\s{3,}", text) if t.strip()]
                where = next((i for i, t in enumerate(labels) if m[0] in t), len(labels) - 1)
                start_at = len(labels) - where
                if start_at <= len(bottom):
                    located_files.append((n + 1, bottom[-start_at]))
    return located_files


def _money_values(texts: list[str]) -> tuple[float | None, float | None, float | None]:
    bad_item = r"sub|sin (?:iva|imp)|base|antes|before|parcial|articulos|items|puntos|ahorr|descuento|unidades"
    strong = _next_to(texts, r"total (?:a pagar|factura|general|importe|final|due|amount)|importe total|total con iva|amount due|grand total|balance due|"
                              r"total \(?(?:eur|usd|dop|mxn|euros)\)?|neto a pagar|a pagar", bad_item)
    weak = _next_to(texts, r"\btotal(?:es)?\b", rf"{bad_item}|total (?:de )?(?:{_TAX})")
    bases = _next_to(texts, r"base imponible|base|sub ?-?total|total sin iva|importe neto|total neto|\bneto\b|net amount|taxable", r"total a pagar")
    shares = _next_to(texts, rf"\b(?:{_TAX})(?![\w])", r"incluido|incl\.|included|sin iva|con iva|base")
    base = bases[-1][1] if bases else None
    possible_taxes = [c for _, c in shares]
    totals = [v for _, v in reversed(strong)] + [v for _, v in reversed(weak)]
    for total in totals:
        for b in reversed([v for _, v in bases]):
            for share in (*possible_taxes, round(sum(possible_taxes), 2)):
                if share and abs(b + share - total) < 0.03:
                    return b, share, total
    if totals:
        return base, possible_taxes[-1] if possible_taxes else None, max(totals[:1] if strong else totals)
    return base, possible_taxes[-1] if possible_taxes else None, None


def _number(texts: list[str], originals: list[str]) -> str:
    label = (r"(?:(?:factura|invoice|fatura)(?: simplificada)? ?(?:n[ºo°.]*|num(?:ero)?\.?|no\.?|number|#)|n[ºo°.]{1,2} ?(?:de )?factura|"
                r"numero de factura|invoice ?#|\be?ncf\b|\bfolio\b|\bfactura ?:|\bfactura\b|\binvoice\b|\btique?t? ?(?:n[ºo°.]*|:)|\bn[ºo°]\.?)")
    for n, text in enumerate(texts):
        for m in re.finditer(rf"{label} ?[:.#]? ?", text):
            for where, raw_data in ((text[m.end() :], originals[n][m.end() :]), (texts[n + 1], originals[n + 1]) if n + 1 < len(texts) else ("", "")):
                value = re.match(r" *([a-z]{0,6}[-/ ]?\d[\w\-/.]{0,20}|[a-z0-9]+(?:[-/][a-z0-9]+)+)", where)
                if value and re.search(r"\d", value[1]) and not re.match(r"fecha|date|nif|cif|rnc|del?\b", value[1]) and not re.fullmatch(r"\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|\d+,\d+", value[1]):
                    return raw_data[value.start(1) : value.end(1)].rstrip(".-/")
    return ""


def _vendor(text_lines: list[tuple[str, float, float]], texts: list[str]) -> str:
    end = next((n for n, t in enumerate(texts) if re.search(r"\bcliente\b|facturar a|bill(?:ed)? to|datos del? (?:cliente|receptor)|receptor|destinatario|ship to", t)),
               len(texts))
    top = text_lines[: max(end, 1)][:25]
    vetoed = re.compile(r"factura|invoice|\btique?t?\b|recibo|fecha|date|pagina|page|\btel|www|@|original|copia|duplicado|^\W*\d[\d\W]*$|"
                        r"calle|avenida|\bavda?\b|\bc/|n\.?i\.?f|c\.?i\.?f|\brnc\b|gracias|bienvenid", re.IGNORECASE)
    for n, (text, _height, _y) in enumerate(top):
        for chunk in re.split(r"\s{3,}", text):
            if (m := _COMPANY.search(chunk)) and len(chunk[: m.start()].strip(" ,.-")) > 1:
                return re.sub(r"^(?:emisor|proveedor|vendedor|from|de)\s*:?\s*", "", chunk[: m.end()], flags=re.IGNORECASE).strip(" ,;-")
    chunks = [(height, -n, t.strip()) for n, (text, height, _y) in enumerate(top) for t in re.split(r"\s{3,}", text)
              if len(t.strip()) > 2 and not vetoed.search(_plan(t)) and re.search(r"[^\W\d_]{3}", t)]
    return max(chunks)[2][:80] if chunks else ""


def read(path: Path) -> Invoice:
    text_lines, by_ocr = _text_lines(path)
    invoice = Invoice(path)
    originals = [r[0] for r in text_lines]
    texts = [_plan(t) for t in originals]
    if not texts:
        invoice.review.append("No text found")
        return invoice
    invoice.date_text = _date_text(texts)
    invoice.number = _number(texts, originals)
    invoice.vendor = _vendor(text_lines, texts)
    tax_ones = [m[1] for t in originals if (m := _FISCAL.search(t))]
    invoice.fiscal = re.sub(r"\s", "", tax_ones[0]) if tax_ones else ""
    invoice.base, invoice.tax, invoice.total = _money_values(texts)
    everything = "\n".join(texts)
    invoice.currency = next((m for m, pattern in _CURRENCIES if re.search(pattern, everything)), "")
    for field_name, name in (("date_text", "the date"), ("vendor", "the supplier"), ("total", "the total")):
        if not getattr(invoice, field_name):
            invoice.review.append(f"Couldn't find {name}")
    if None not in (invoice.base, invoice.tax, invoice.total):
        if abs(invoice.base + invoice.tax - invoice.total) >= 0.03:
            invoice.review.append("Base + tax doesn't add up to the total")
    elif invoice.total is not None:
        invoice.review.append("No tax breakdown")
    if by_ocr:
        invoice.review.append("Read from an image")
    return invoice


def to_excel(sources: list[Path], target: Path) -> Path:
    invoices = []
    for n, path in enumerate(sources):
        current_task().verify()
        try:
            invoices.append(read(path))
        except Cancelled:
            raise
        except ConversionError as e:
            invoices.append(Invoice(path, review=[str(e)]))
        current_task().progress((n + 1) / len(sources))
    if not any(f.total is not None or f.date_text or f.number for f in invoices):
        raise ConversionError("No invoice was recognized in these files.")
    previews: dict[tuple, Invoice] = {}
    for f in invoices:
        key = (f.vendor.lower(), f.number.lower(), f.total)
        if f.number and f.total is not None and key in previews:
            f.review.insert(0, f"Duplicate: same as {previews[key].file.name}")
        previews.setdefault(key, f)
    _write(invoices, target)
    return target


def _write(invoices: list[Invoice], target: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    columns = (("Date", 12), ("Number", 20), ("Supplier", 34), ("NIF / RNC / RFC", 18), ("Base", 13), ("Tax", 13), ("Total", 13),
                ("Currency", 9), ("File", 34), ("Check", 48))
    book = Workbook()
    sheet = book.active
    sheet.title = "Invoices"
    sheet.append([c for c, _ in columns])
    serious, mild = PatternFill("solid", fgColor="F8D7DA"), PatternFill("solid", fgColor="FFF3CD")
    for f in invoices:
        sheet.append([f.date_text, None, None, None, f.base, f.tax, f.total, f.currency, None, "; ".join(f.review)])
        n = sheet.max_row
        for c, text in ((2, f.number), (3, f.vendor), (4, f.fiscal), (9, f.file.name)):
            sheet.cell(n, c).value = ILLEGAL_CHARACTERS_RE.sub("", text)
            sheet.cell(n, c).data_type = "s"
        try:
            sheet.cell(n, 9).hyperlink = f.file.resolve().as_uri()
            sheet.cell(n, 9).font = Font(color="0563C1", underline="single")
        except ValueError:
            pass
        sheet.cell(n, 1).number_format = "yyyy-mm-dd"
        for c in (5, 6, 7):
            sheet.cell(n, c).number_format = "#,##0.00"
        if f.review:
            sheet.cell(n, 10).fill = mild if f.total is not None and f.date_text and "Duplicate" not in f.review[0] else serious
            sheet.cell(n, 10).alignment = Alignment(wrap_text=True, vertical="top")
    last_one = len(invoices) + 1
    for c, (_name, width) in enumerate(columns, 1):
        sheet.column_dimensions[get_column_letter(c)].width = width
        sheet.cell(1, c).font = Font(bold=True, color="FFFFFF")
        sheet.cell(1, c).fill = PatternFill("solid", fgColor="2F5597")
    currencies = sorted({f.currency for f in invoices if f.total is not None})
    for k, currency in enumerate(currencies):
        n = last_one + 2 + k
        sheet.cell(n, 4, f"Total {currency or 'no currency'}").font = Font(bold=True)
        for c in (5, 6, 7):
            letter = get_column_letter(c)
            sheet.cell(n, c, f'=SUMIFS({letter}2:{letter}{last_one},H2:H{last_one},"{currency}")').number_format = "#,##0.00"
            sheet.cell(n, c).font = Font(bold=True)
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{last_one}"
    book.save(target)
