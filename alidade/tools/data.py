from __future__ import annotations

import csv
import datetime as dt
import html
import io
import json
import re
import sqlite3
import tomllib
from contextlib import closing
from pathlib import Path
from xml.sax.saxutils import escape

from ..processes import ConversionError

Table = tuple[list[str], list[list[object]]]


def _text(path: Path) -> str:
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def _value(text: str) -> object:
    if re.fullmatch(r"-?(0|[1-9]\d{0,14})", text):
        return int(text)
    if re.fullmatch(r"-?(0|[1-9]\d*)\.\d+", text):
        return float(text)
    return text if text != "" else None


def _uniques(columns: list[object]) -> list[str]:
    seen_files: dict[str, int] = {}
    output = []
    for i, column in enumerate(columns, start=1):
        name = str(column).replace("\0", "").strip() if column not in (None, "") else f"column_{i}"
        seen_files[name] = seen_files.get(name, 0) + 1
        output.append(name if seen_files[name] == 1 else f"{name}_{seen_files[name]}")
    return output


def _native_json(value: object) -> object:
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.hex()
    return str(value)


def _structure(source: Path) -> object:
    ext = source.suffix.lower()
    try:
        if ext == ".toml":
            return tomllib.loads(_text(source))
        if ext in (".jsonl", ".ndjson"):
            return [json.loads(l) for l in _text(source).splitlines() if l.strip()]
        if ext == ".json":
            return json.loads(_text(source))
    except (json.JSONDecodeError, tomllib.TOMLDecodeError) as e:
        raise ConversionError(f"{source.name} has a syntax error: {e}") from e
    tables = read_tables(source)
    records = {n: [dict(zip(c, f)) for f in rows] for n, (c, rows) in tables.items()}
    return next(iter(records.values())) if len(records) == 1 else records


def _from_records(records: list[object]) -> Table:
    if not all(isinstance(r, dict) for r in records):
        return ["value"], [[r] for r in records]
    columns: dict[str, None] = {}
    for registry in records:
        columns.update(dict.fromkeys(registry))
    return list(columns), [[r.get(c) for c in columns] for r in records]


def read_tables(source: Path) -> dict[str, Table]:
    ext = source.suffix.lower()
    if ext in (".csv", ".tsv"):
        text = _text(source)
        separator = "\t"
        if ext == ".csv":
            first_one = text.partition("\n")[0]
            separator = max(",;\t|", key=first_one.count)
        rows = [f for f in csv.reader(io.StringIO(text, newline=""), delimiter=separator) if f]
        if not rows:
            raise ConversionError("The table is empty.")
        columns = _uniques(list(rows[0]))
        width = len(columns)
        return {source.stem: (columns, [[_value(v) for v in (f + [""] * width)[:width]] for f in rows[1:]])}
    if ext in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        book = load_workbook(source, read_only=True, data_only=True)
        tables = {}
        try:
            for sheet in book.worksheets:
                rows = [list(f) for f in sheet.iter_rows(values_only=True) if any(v is not None for v in f)]
                if rows:
                    tables[sheet.title] = (_uniques(rows[0]), rows[1:])
        finally:
            book.close()
        if not tables:
            raise ConversionError("The workbook has no data.")
        return tables
    if ext in (".sqlite", ".db", ".sqlite3"):
        try:
            with closing(sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)) as base:
                names = [n for (n,) in base.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
                tables = {}
                for name in names:
                    cursor = base.execute(f"SELECT * FROM {_id(name)}")
                    tables[name] = ([d[0] for d in cursor.description], [list(f) for f in cursor])
        except sqlite3.DatabaseError as e:
            raise ConversionError(f"{source.name} isn't a valid SQLite database.") from e
        if not tables:
            raise ConversionError("The database has no tables.")
        return tables
    if ext in (".vcf", ".ics"):
        from . import contacts

        return {source.stem: _from_records(contacts.read(source))}
    data = _structure(source)
    if isinstance(data, list):
        return {source.stem: _from_records(data)}
    if isinstance(data, dict):
        listings = {k: v for k, v in data.items() if isinstance(v, list) and v and all(isinstance(r, dict) for r in v)}
        if listings:
            return {k: _from_records(v) for k, v in listings.items()}
        return {source.stem: (["key", "value"], [[k, v] for k, v in data.items()])}
    return {source.stem: (["value"], [[data]])}


def _id(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _cell(value: object) -> object:
    if isinstance(value, bool):
        return int(value)
    if value is None or isinstance(value, (int, float, str, bytes)):
        return value
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=_native_json)
    return str(_native_json(value))


def _sql_type(column: list[object]) -> str:
    values = [v for v in column if v is not None]
    if values and all(isinstance(v, int) for v in values):
        return "INTEGER"
    if values and all(isinstance(v, (int, float)) for v in values):
        return "REAL"
    return "TEXT"


def _create_table(name: str, columns: list[str], rows: list[list[object]]) -> str:
    definitions = ", ".join(f"{_id(c)} {_sql_type([f[i] for f in rows])}" for i, c in enumerate(columns))
    return f"CREATE TABLE {_id(name)} ({definitions})"


def _literal(value: object) -> str:
    value = _cell(value)
    if value is None:
        return "NULL"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, bytes):
        return f"X'{value.hex()}'"
    return "'" + str(value).replace("'", "''") + "'"


def _yaml(value: object, level: int = 0) -> str:
    margin = "  " * level
    if isinstance(value, dict) and value:
        lines = []
        for key, v in value.items():
            name = _yaml_scalar(str(key))
            nested = isinstance(v, (dict, list)) and v
            lines.append(f"{margin}{name}:" + ("\n" + _yaml(v, level + 1) if nested else " " + _yaml(v)))
        return "\n".join(lines)
    if isinstance(value, list) and value:
        lines = []
        for v in value:
            if isinstance(v, (dict, list)) and v:
                lines.append(f"{margin}- " + _yaml(v, level + 1).lstrip())
            else:
                lines.append(f"{margin}- {_yaml(v)}")
        return "\n".join(lines)
    return _yaml_scalar(value)


def _yaml_scalar(value: object) -> str:
    if isinstance(value, str):
        ambiguous = value.lower() in {"true", "false", "null", "yes", "no", "on", "off", "~", ""}
        if not ambiguous and re.fullmatch(r"[A-Za-zÀ-ÿ_][\wÀ-ÿ ./()%+-]*", value) and value == value.strip():
            return value
        return json.dumps(value, ensure_ascii=False)
    return json.dumps(value, ensure_ascii=False, default=_native_json)


def _toml_key(key: object) -> str:
    text = str(key)
    return text if re.fullmatch(r"[A-Za-z0-9_-]+", text) else json.dumps(text, ensure_ascii=False)


def _toml_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, dict):
        return "{" + ", ".join(f"{_toml_key(k)} = {_toml_value(v)}" for k, v in value.items() if v is not None) + "}"
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value if v is not None) + "]"
    if isinstance(value, (int, float)):
        return repr(value)
    return json.dumps(str(value), ensure_ascii=False)


def _toml(data: dict, prefix: str = "") -> str:
    simple_ones, tables = [], []
    for key, value in data.items():
        if value is None:
            continue
        path = f"{prefix}.{_toml_key(key)}" if prefix else _toml_key(key)
        if isinstance(value, dict):
            tables.append(f"\n[{path}]\n{_toml(value, path)}")
        elif isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
            tables.extend(f"\n[[{path}]]\n{_toml(v, path)}" for v in value)
        else:
            simple_ones.append(f"{_toml_key(key)} = {_toml_value(value)}\n")
    return "".join(simple_ones + tables)


def _xml(name: str, value: object, level: int = 0) -> str:
    label = re.sub(r"[^\w.-]", "_", name) or "element"
    if not re.match(r"[^\W\d]", label):
        label = "_" + label
    margin = "  " * level
    if isinstance(value, dict):
        inside = "".join(
            "".join(_xml(str(k), e, level + 1) for e in v) if isinstance(v, list) else _xml(str(k), v, level + 1)
            for k, v in value.items()
        )
        return f"{margin}<{label}>\n{inside}{margin}</{label}>\n"
    if isinstance(value, list):
        inside = "".join(_xml("element", v, level + 1) for v in value)
        return f"{margin}<{label}>\n{inside}{margin}</{label}>\n"
    if value is None:
        return f"{margin}<{label}/>\n"
    text = str(value).lower() if isinstance(value, bool) else str(value)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    return f"{margin}<{label}>{escape(text)}</{label}>\n"


def convert(source: Path, target: Path) -> Path:
    ext = target.suffix.lower()
    if ext in (".json", ".jsonl", ".yaml", ".toml", ".xml"):
        data = _structure(source)
        if ext == ".json":
            output = json.dumps(data, ensure_ascii=False, indent=2, default=_native_json) + "\n"
        elif ext == ".jsonl":
            rows = data if isinstance(data, list) else [data]
            output = "".join(json.dumps(f, ensure_ascii=False, default=_native_json) + "\n" for f in rows)
        elif ext == ".yaml":
            output = _yaml(json.loads(json.dumps(data, default=_native_json))) + "\n"
        elif ext == ".toml":
            output = _toml(data if isinstance(data, dict) else {"data": data}).lstrip()
        else:
            output = '<?xml version="1.0" encoding="UTF-8"?>\n' + _xml("data", data)
        target.write_text(output, encoding="utf-8", newline="\n")
        return target

    tables = read_tables(source)
    if ext in (".csv", ".tsv"):
        several = len(tables) > 1
        for n, (name, (columns, rows)) in enumerate(tables.items()):
            cleaned = re.sub(r'[<>:"/\\|?*]', "_", name)
            path = target if n == 0 or not several else target.with_name(f"{target.stem}_{cleaned}{ext}")
            with path.open("w", encoding="utf-8-sig", newline="") as file:
                writer = csv.writer(file, delimiter="\t" if ext == ".tsv" else ",")
                writer.writerow(columns)
                writer.writerows([_cell(v) for v in f] for f in rows)
        return target
    if ext == ".xlsx":
        _to_xlsx(tables, target)
        return target
    if ext == ".sqlite":
        target.unlink(missing_ok=True)
        with closing(sqlite3.connect(target)) as base, base:
            for name, (columns, rows) in tables.items():
                base.execute(_create_table(name, columns, rows))
                marks = ", ".join("?" * len(columns))
                base.executemany(f"INSERT INTO {_id(name)} VALUES ({marks})", [[_cell(v) for v in f] for f in rows])
        return target
    if ext == ".sql":
        parts = []
        for name, (columns, rows) in tables.items():
            parts.append(_create_table(name, columns, rows) + ";\n")
            listing = ", ".join(_id(c) for c in columns)
            for i in range(0, len(rows), 500):
                values = ",\n  ".join("(" + ", ".join(_literal(v) for v in f) + ")" for f in rows[i:i + 500])
                parts.append(f"INSERT INTO {_id(name)} ({listing}) VALUES\n  {values};\n")
        target.write_text("BEGIN;\n" + "\n".join(parts) + "COMMIT;\n", encoding="utf-8", newline="\n")
        return target
    if ext == ".md":
        def cell(v: object) -> str:
            return "" if v is None else str(_cell(v)).replace("|", "\\|").replace("\n", "<br>")

        parts = []
        for name, (columns, rows) in tables.items():
            if len(tables) > 1:
                parts.append(f"## {name}\n")
            parts.append("| " + " | ".join(cell(c) for c in columns) + " |")
            parts.append("|" + " --- |" * len(columns))
            parts.extend("| " + " | ".join(cell(v) for v in f) + " |" for f in rows)
            parts.append("")
        target.write_text("\n".join(parts), encoding="utf-8", newline="\n")
        return target
    if ext == ".html":
        _to_html(source.stem, tables, target)
        return target
    raise ConversionError(f"Can't write {target.suffix}.")


def _to_xlsx(tables: dict[str, Table], target: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Font
    from openpyxl.utils import get_column_letter

    book = Workbook()
    book.remove(book.active)
    for name, (columns, rows) in tables.items():
        sheet = book.create_sheet(re.sub(r"[\[\]:*?/\\]", "_", name)[:31] or "Data")
        for f, row in enumerate([columns, *rows], start=1):
            for c, value in enumerate(row, start=1):
                value = value if isinstance(value, (dt.datetime, dt.date, dt.time)) else _cell(value)
                cell = sheet.cell(f, c)
                if isinstance(value, (str, bytes)):
                    text = value.hex() if isinstance(value, bytes) else value
                    cell.value = ILLEGAL_CHARACTERS_RE.sub("", text)[:32767]
                    cell.data_type = "s"
                else:
                    cell.value = value
        for c, column in enumerate(columns, start=1):
            sheet.cell(1, c).font = Font(bold=True)
            length = max([len(str(column)), *(len(str(f[c - 1])) for f in rows[:200] if f[c - 1] is not None)])
            sheet.column_dimensions[get_column_letter(c)].width = min(60, length + 3)
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
    book.save(str(target))


def _to_html(title: str, tables: dict[str, Table], target: Path) -> None:
    parts = []
    for name, (columns, rows) in tables.items():
        header = "".join(f"<th>{html.escape(str(c))}</th>" for c in columns)
        body = "".join(
            "<tr>" + "".join(f"<td>{html.escape(str(_cell(v))) if v is not None else ''}</td>" for v in f) + "</tr>"
            for f in rows
        )
        parts.append(f"<h2>{html.escape(name)} <small>{len(rows)} rows</small></h2>"
                      f"<div class=t><table><thead><tr>{header}</tr></thead><tbody>{body}</tbody></table></div>")
    target.write_text(
        f"<!doctype html><html lang=en><meta charset=utf-8><title>{html.escape(title)}</title><style>"
        "body{font:14px 'Segoe UI',sans-serif;margin:32px;color:#1f2328}input{padding:9px 12px;width:280px;"
        "border:1px solid #c9cfd7;border-radius:8px}small{color:#6b7178;font-weight:400}.t{overflow:auto}"
        "table{border-collapse:collapse}th,td{padding:7px 12px;border-bottom:1px solid #e3e6ea;text-align:left}"
        "th{position:sticky;top:0;background:#f5f6f8;cursor:pointer}</style>"
        "<input id=q placeholder='Search…' aria-label=Search>" + "".join(parts) + "<script>"
        "q.oninput=()=>{const t=q.value.toLowerCase();document.querySelectorAll('tbody tr').forEach(r=>"
        "r.hidden=!r.textContent.toLowerCase().includes(t))};document.querySelectorAll('th').forEach(h=>h.onclick=()=>{"
        "const b=h.closest('table').tBodies[0],i=h.cellIndex,d=h.dataset.d=h.dataset.d=='1'?'-1':'1';"
        "[...b.rows].sort((x,y)=>d*x.cells[i].textContent.localeCompare(y.cells[i].textContent,undefined,{numeric:true}))"
        ".forEach(r=>b.append(r))})</script></html>",
        encoding="utf-8",
    )
