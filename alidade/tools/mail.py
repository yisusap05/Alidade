from __future__ import annotations

import base64
import datetime as dt
import html
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from ..processes import ConversionError

_POLICY = "default-src 'none'; img-src data:; style-src 'unsafe-inline'; font-src data:"
_STYLE = ("body{font:15px/1.5 'Segoe UI',sans-serif;color:#1b1b1b;margin:32px}table.head{border-bottom:1px solid #ccc;margin-bottom:20px;padding-bottom:12px}"
          "table.head th{text-align:left;color:#666;font-weight:400;padding:2px 18px 2px 0;vertical-align:top}pre.plain{white-space:pre-wrap;font:inherit}img{max-width:100%}")


@dataclass
class Attachment:
    name: str
    data: bytes
    cid: str = ""
    kind: str = ""


@dataclass
class Mail:
    head: list[tuple[str, str]] = field(default_factory=list)
    page: str = ""
    text: str = ""
    attachments: list[Attachment] = field(default_factory=list)


def _from_eml(source: Path) -> Mail:
    from email import policy
    from email.parser import BytesParser

    with source.open("rb") as file:
        message = BytesParser(policy=policy.default).parse(file)
    if not message.keys():
        raise ConversionError(f"{source.name} isn't an email.")
    mail = Mail([(h, str(message[h])) for h in ("Subject", "From", "To", "Cc", "Date") if message[h]])
    for kind in ("html", "plain"):
        part = message.get_body((kind,))
        if part is None:
            continue
        try:
            content = part.get_content()
        except LookupError:
            content = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
        if kind == "html":
            mail.page = content
        else:
            mail.text = content
    bodies = {id(message.get_body((kind,))) for kind in ("html", "plain")}
    for part in message.walk():
        if part.is_multipart() and part.get_content_type() != "message/rfc822" or id(part) in bodies:
            continue
        name, cid = part.get_filename() or "", str(part.get("Content-ID") or "").strip(" <>")
        if part.get_content_type() == "message/rfc822":
            inner = part.get_payload(0)
            mail.attachments.append(Attachment(name or f"{inner.get('Subject') or 'message'}.eml", inner.as_bytes()))
        elif name or cid:
            mail.attachments.append(Attachment(name, part.get_payload(decode=True) or b"", cid, part.get_content_type()))
    return mail


def _from_msg(source: Path) -> Mail:
    import pythoncom
    from win32com import storagecon

    mode = storagecon.STGM_READ | storagecon.STGM_SHARE_EXCLUSIVE
    try:
        storage = pythoncom.StgOpenStorage(str(source.resolve()), None, storagecon.STGM_READ | storagecon.STGM_SHARE_DENY_WRITE)
    except pythoncom.com_error as e:
        raise ConversionError(f"{source.name} isn't an Outlook message, or it's open in another program.") from e

    def names(place: object) -> dict[str, int]:
        listing, found = place.EnumElements(), {}
        while entry := listing.Next():
            found[entry[0][0]] = entry[0][1]
        return found

    def stream(place: object, name: str) -> bytes:
        opened = place.OpenStream(name, None, mode, 0)
        return opened.Read(opened.Stat()[2])

    def value(place: object, there: dict[str, int], label: str) -> str:
        for kind, encoding in (("001F", "utf-16-le"), ("001E", "cp1252")):
            if (name := f"__substg1.0_{label}{kind}") in there:
                return stream(place, name).decode(encoding, "replace").strip("\0")
        return ""

    def binary(place: object, there: dict[str, int], label: str) -> bytes:
        name = f"__substg1.0_{label}0102"
        return stream(place, name) if there.get(name) == storagecon.STGTY_STREAM else b""

    there = names(storage)
    if "__properties_version1.0" not in there:
        raise ConversionError(f"{source.name} isn't an Outlook message.")
    sender, address = value(storage, there, "0C1A"), value(storage, there, "5D01") or value(storage, there, "0C1F")
    if "@" in address and address != sender:
        sender = f"{sender} <{address}>".strip()
    moment = ""
    fixed = stream(storage, "__properties_version1.0")
    for at in range(32, len(fixed) - 15, 16):
        if fixed[at:at + 4] in (b"\x40\x00\x39\x00", b"\x40\x00\x06\x0e") and not moment:
            ticks = int.from_bytes(fixed[at + 8:at + 16], "little")
            if ticks:
                moment = f"{dt.datetime(1601, 1, 1) + dt.timedelta(microseconds=ticks // 10):%Y-%m-%d %H:%M} UTC"
    head = [("Subject", value(storage, there, "0037")), ("From", sender), ("To", value(storage, there, "0E04")),
            ("Cc", value(storage, there, "0E03")), ("Date", moment)]
    mail = Mail([(k, v) for k, v in head if v], text=value(storage, there, "1000"))
    page = binary(storage, there, "1013")
    if page:
        declared = re.search(rb"charset=[\"']?([\w-]+)", page[:3000])
        try:
            mail.page = page.decode(declared[1].decode() if declared else "utf-8", "replace")
        except LookupError:
            mail.page = page.decode("utf-8", "replace")
    else:
        mail.page = value(storage, there, "1013")
    for name, kind in there.items():
        if not name.startswith("__attach_version1.0") or kind != storagecon.STGTY_STORAGE:
            continue
        place = storage.OpenStorage(name, None, mode, None, 0)
        inside = names(place)
        mail.attachments.append(Attachment(value(place, inside, "3707") or value(place, inside, "3704"), binary(place, inside, "3701"),
                                           value(place, inside, "3712").strip("<>"), value(place, inside, "370E")))
    return mail


def read(source: Path) -> Mail:
    mail = _from_msg(source) if source.suffix.lower() == ".msg" else _from_eml(source)
    if not (mail.page.strip() or mail.text.strip() or mail.head):
        raise ConversionError(f"{source.name} is empty.")
    return mail


def _without_tags(page: str) -> str:
    page = re.sub(r"(?is)<(script|style|head|title)\b.*?</\1\s*>", " ", page)
    page = re.sub(r"(?i)<br\s*/?>|</(?:p|div|tr|li|h[1-6])\s*>", "\n", page)
    text = html.unescape(re.sub(r"(?s)<!--.*?-->|<[^>]+>", " ", page))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(re.sub(r"[ \t\xa0]+", " ", line).strip() for line in text.splitlines())).strip()


def _attached(mail: Mail) -> list[Attachment]:
    return [a for a in mail.attachments if a.data and a.name and not (a.cid and f"cid:{a.cid}" in mail.page)]


def text_of(source: Path) -> str:
    mail = read(source)
    parts = ["\n".join(f"{k}: {v}" for k, v in mail.head), mail.text.strip() or _without_tags(mail.page)]
    if names := [a.name for a in _attached(mail)]:
        parts.append("Attachments: " + ", ".join(names))
    return "\n\n".join(p for p in parts if p)


def _page(mail: Mail) -> str:
    body = mail.page
    if body.strip():
        body = re.sub(r"(?is)<(script|iframe|object|embed|form)\b.*?</\1\s*>", "", body)
        body = re.sub(r"(?is)<!doctype[^>]*>|</?(?:html|head|body|meta|base|link|script|iframe|object|embed|form|title)\b[^>]*>", "", body)
        for a in mail.attachments:
            if a.cid and a.data:
                kind = a.kind if a.kind.startswith("image/") else "image/png"
                body = body.replace(f"cid:{a.cid}", f"data:{kind};base64,{base64.b64encode(a.data).decode()}")
    else:
        body = f'<pre class="plain">{html.escape(mail.text)}</pre>'
    rows = list(mail.head)
    if names := [a.name for a in _attached(mail)]:
        rows.append(("Attachments", ", ".join(names)))
    head = "".join(f"<tr><th>{html.escape(k)}</th><td>{html.escape(v)}</td></tr>" for k, v in rows)
    title = html.escape(dict(mail.head).get("Subject", "Email"))
    return (f'<!DOCTYPE html>\n<html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="{_POLICY}">'
            f'<title>{title}</title><style>{_STYLE}</style></head><body><table class="head">{head}</table>\n{body}\n</body></html>')


def convert(source: Path, target: Path) -> Path:
    from .pdf import html_to_pdf

    kind = target.suffix.lower()
    if kind == ".txt":
        target.write_text(text_of(source) + "\n", encoding="utf-8")
        return target
    page = _page(read(source))
    if kind == ".html":
        target.write_text(page, encoding="utf-8")
        return target
    with tempfile.TemporaryDirectory(prefix="alidade-mail-", ignore_cleanup_errors=True) as tmp:
        step = Path(tmp) / "mail.html"
        step.write_text(page, encoding="utf-8")
        return html_to_pdf(step, target)


def attachments(source: Path, folder: Path) -> Path:
    found = _attached(read(source))
    if not found:
        raise ConversionError("This email has no attachments.")
    folder.mkdir(parents=True)
    used: set[str] = set()
    for a in found:
        clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", a.name).strip(" .")[-120:] or "attachment"
        if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", clean):
            clean = f"_{clean}"
        stem, dot, end = clean.rpartition(".")
        name, n = clean, 2
        while name.lower() in used:
            name = f"{stem} ({n}).{end}" if dot else f"{clean} ({n})"
            n += 1
        used.add(name.lower())
        (folder / name).write_bytes(a.data)
    return folder
