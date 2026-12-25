from __future__ import annotations

import datetime as dt
import quopri
import re
from pathlib import Path

from ..processes import ConversionError

Entry = tuple[str, dict[str, str], str]


def _entries(text: str) -> list[Entry]:
    lines: list[str] = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if line[:1] in (" ", "\t") and lines:
            lines[-1] += line[1:]
        elif lines and lines[-1].endswith("=") and "QUOTED-PRINTABLE" in lines[-1].partition(":")[0].upper():
            lines[-1] = lines[-1][:-1] + line
        else:
            lines.append(line)
    entries = []
    for line in lines:
        m = re.match(r'((?:[^":;]|"[^"]*")+)((?:;(?:[^":;]|"[^"]*")*)*):(.*)', line, re.S)
        if not m:
            continue
        options = {}
        for option in re.findall(r';((?:[^";]|"[^"]*")*)', m[2]):
            key, equals, value = option.partition("=")
            options[key.upper() if equals else "TYPE"] = value.strip('"') if equals else key
            if key.upper() == "QUOTED-PRINTABLE":
                options["ENCODING"] = key
        value = m[3]
        if options.get("ENCODING", "").upper() == "QUOTED-PRINTABLE":
            try:
                value = quopri.decodestring(value.encode("latin-1", "replace")).decode(options.get("CHARSET", "utf-8"), "replace")
            except LookupError:
                value = quopri.decodestring(value.encode("latin-1", "replace")).decode("utf-8", "replace")
        entries.append((m[1].rpartition(".")[2].upper(), options, value))
    return entries


def _plain(value: str) -> str:
    return re.sub(r"\\(.)", lambda m: "\n" if m[1] in "nN" else m[1], value).strip()


def _parts(value: str) -> list[str]:
    return [_plain(p) for p in re.split(r"(?<!\\);", value)]


def _blocks(entries: list[Entry], kind: str) -> list[list[Entry]]:
    found, block, depth = [], None, 0
    for entry in entries:
        name, _, value = entry
        if name == "BEGIN":
            if block is None and value.strip().upper() == kind:
                block, depth = [], 0
            elif block is not None:
                depth += 1
        elif name == "END" and block is not None:
            if depth:
                depth -= 1
            else:
                found.append(block)
                block = None
        elif block is not None and not depth:
            block.append(entry)
    return found


def _put(row: dict[str, object], column: str, value: object) -> None:
    if value in ("", None):
        return
    n, name = 2, column
    while name in row:
        if row[name] == value:
            return
        name, n = f"{column} {n}", n + 1
    row[name] = value


_CARD = {"TEL": "Phone", "EMAIL": "Email", "TITLE": "Job title", "BDAY": "Birthday", "URL": "Website", "NOTE": "Notes", "NICKNAME": "Nickname"}


def cards(text: str) -> list[dict[str, object]]:
    rows = []
    for block in _blocks(_entries(text), "VCARD"):
        row: dict[str, object] = {}
        given = {name: value for name, _, value in reversed(block)}
        last, first, middle, *_ = _parts(given.get("N", "")) + ["", "", ""]
        whole = " ".join(p for p in (first, middle, last) if p)
        _put(row, "Name", _plain(given.get("FN", "")) or whole)
        _put(row, "First name", first)
        _put(row, "Last name", last)
        for name, _, value in block:
            if name in _CARD:
                _put(row, _CARD[name], re.sub(r"(?i)^(?:tel|mailto):", "", _plain(value)))
            elif name == "ORG":
                _put(row, "Company", ", ".join(p for p in _parts(value) if p))
            elif name == "ADR":
                _put(row, "Address", ", ".join(p.replace("\n", ", ") for p in _parts(value) if p))
        if row:
            rows.append(row)
    if not rows:
        raise ConversionError("There are no contacts in this file.")
    return rows


def _moment(value: str) -> dt.datetime | dt.date | str:
    value = value.strip()
    for pattern in ("%Y%m%dT%H%M%S", "%Y%m%dT%H%M"):
        try:
            return dt.datetime.strptime(value.rstrip("Zz"), pattern)
        except ValueError:
            pass
    try:
        return dt.datetime.strptime(value, "%Y%m%d").date()
    except ValueError:
        return value


def events(text: str) -> list[dict[str, object]]:
    rows = []
    for block in _blocks(_entries(text), "VEVENT"):
        row: dict[str, object] = dict.fromkeys(("Title", "Start", "End", "All day", "Time zone", "Place", "Description", "Organizer", "Repeats"), "")
        for name, options, value in block:
            if name in ("DTSTART", "DTEND"):
                moment = _moment(value)
                whole_day = isinstance(moment, dt.date) and not isinstance(moment, dt.datetime)
                if name == "DTSTART":
                    row["Start"], row["All day"] = moment, "Yes" if whole_day else "No"
                    row["Time zone"] = "UTC" if value.strip()[-1:] in "Zz" and value.strip() else options.get("TZID", "")
                else:
                    row["End"] = moment - dt.timedelta(days=1) if whole_day else moment
            elif column := {"SUMMARY": "Title", "LOCATION": "Place", "DESCRIPTION": "Description"}.get(name):
                row[column] = _plain(value)
            elif name == "ORGANIZER":
                row["Organizer"] = options.get("CN") or re.sub(r"(?i)^mailto:", "", value)
            elif name == "RRULE":
                row["Repeats"] = value
        rows.append(row)
    if not rows:
        raise ConversionError("There are no events in this calendar.")
    return rows


def read(source: Path) -> list[dict[str, object]]:
    from .data import _text

    return cards(_text(source)) if source.suffix.lower() == ".vcf" else events(_text(source))
