import json
import tempfile
import unittest
from email.message import EmailMessage
from pathlib import Path

import pymupdf

from alidade.actions import actions_for, family
from alidade.config import Config
from alidade.converters import convert
from alidade.kinds import TARGETS_BY_SOURCE, Format, Request, format_of
from alidade.processes import ConversionError
from alidade.tools import contacts, mail, reading

PIXEL = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c63f8cfc0f01f0005000"
                      "1ff89993d1d0000000049454e44ae426082")

CARDS = ("BEGIN:VCARD\r\nVERSION:3.0\r\nN:Rivera;Ana;María;;\r\nFN:Ana Rivera\r\nORG:Bridge Works;Design\r\nTEL;TYPE=CELL:+1 555 0100\r\n"
         "item1.TEL:+1 555 0101\r\nEMAIL;TYPE=\"home,pref\":ana@example.com\r\nADR;TYPE=HOME:;;12 Main St;Ponce;PR;00716;\r\n"
         "NOTE:First line\\nSecond\\, with a comma and a very lo\r\n ng tail\r\nEND:VCARD\r\n"
         "BEGIN:VCARD\r\nVERSION:2.1\r\nN;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:Pe=C3=B1a;Jos=C3=A9;;;\r\nTEL;CELL:555 0102\r\nEND:VCARD\r\n")

EVENTS = ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nBEGIN:VEVENT\r\nSUMMARY:Site visit\\, north\r\nDTSTART;TZID=America/Puerto_Rico:20261228T090000\r\n"
          "DTEND;TZID=America/Puerto_Rico:20261228T103000\r\nLOCATION:Dock 4\r\nORGANIZER;CN=\"Ana: Works\":mailto:ana@example.com\r\n"
          "BEGIN:VALARM\r\nDESCRIPTION:Reminder\r\nEND:VALARM\r\nEND:VEVENT\r\n"
          "BEGIN:VEVENT\r\nSUMMARY:Holiday\r\nDTSTART;VALUE=DATE:20270101\r\nDTEND;VALUE=DATE:20270102\r\nRRULE:FREQ=YEARLY\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")


def write_msg(path: Path) -> None:
    import pythoncom
    from win32com import storagecon as c

    mode = c.STGM_CREATE | c.STGM_READWRITE | c.STGM_SHARE_EXCLUSIVE
    root = pythoncom.StgCreateDocfile(str(path), mode, 0)

    def put(place: object, name: str, data: bytes) -> None:
        stream = place.CreateStream(name, mode, 0, 0)
        stream.Write(data)

    ticks = 134114400000000000
    put(root, "__properties_version1.0", bytes(32) + b"\x40\x00\x39\x00" + bytes(4) + ticks.to_bytes(8, "little"))
    for label, text in (("0037", "Beam é report"), ("0C1A", "Ana"), ("5D01", "ana@example.com"), ("0E04", "Luis"), ("1000", "The beam is fine.")):
        put(root, f"__substg1.0_{label}001F", text.encode("utf-16-le"))
    piece = root.CreateStorage("__attach_version1.0_#00000000", mode, 0, 0)
    put(piece, "__substg1.0_3707001F", "loads.csv".encode("utf-16-le"))
    put(piece, "__substg1.0_37010102", b"a,b\n1,2\n")
    root.Commit(0)


class Mails(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)

    def eml(self, body="<p>Hello <b>Luis</b></p><img src='cid:logo'><script>alert(1)</script><img src='https://example.com/track.png'>"):
        message = EmailMessage()
        message["Subject"], message["From"], message["To"] = "Señal <1>", "Ana <ana@example.com>", "luis@example.com"
        message.set_content("Hello Luis")
        message.add_alternative(body, subtype="html")
        message.get_payload()[1].add_related(PIXEL, "image", "png", cid="<logo>", filename="logo.png")
        for name in ("plan.txt", "plan.txt", "..\\..\\evil:.txt", "CON.txt"):
            message.add_attachment(b"data", "application", "octet-stream", filename=name)
        path = self.dir / "note.eml"
        path.write_bytes(message.as_bytes())
        return path

    def go(self, source, extension):
        target = self.dir / f"out.{extension}"
        result = convert(Request(source, target, format_of(source), Format(extension)))
        self.assertTrue(result.ok, result.error)
        return target

    def test_an_email_becomes_text_page_and_pdf(self):
        source = self.eml()
        text = self.go(source, "txt").read_text("utf-8")
        self.assertIn("Subject: Señal <1>", text)
        self.assertIn("Hello Luis", text)
        page = self.go(source, "html").read_text("utf-8")
        self.assertIn("Se\u00f1al &lt;1&gt;", page)
        self.assertIn("data:image/png;base64,", page)
        self.assertNotIn("<script", page)
        self.assertIn("default-src 'none'", page)
        with pymupdf.open(self.go(source, "pdf")) as pdf:
            self.assertIn("Hello Luis", pdf[0].get_text())

    def test_attachments_come_out_with_safe_names(self):
        folder = mail.attachments(self.eml(), self.dir / "files")
        names = sorted(p.name for p in folder.iterdir())
        self.assertEqual(len(names), 4)
        self.assertIn("plan (2).txt", names)
        self.assertIn("_CON.txt", names)
        self.assertEqual({p.parent for p in folder.iterdir()}, {folder})
        self.assertNotIn("logo.png", names)

    def test_an_email_without_attachments_says_so(self):
        path = self.dir / "a.eml"
        path.write_text("Subject: Hi\n\nText\n", "utf-8")
        with self.assertRaisesRegex(ConversionError, "no attachments"):
            mail.attachments(path, self.dir / "files")
        self.assertFalse((self.dir / "files").exists())

    def test_an_outlook_message(self):
        source = self.dir / "report.msg"
        write_msg(source)
        text = self.go(source, "txt").read_text("utf-8")
        for piece in ("Beam é report", "Ana <ana@example.com>", "The beam is fine.", "loads.csv", "UTC"):
            self.assertIn(piece, text)
        self.assertEqual((mail.attachments(source, self.dir / "files") / "loads.csv").read_bytes(), b"a,b\n1,2\n")
        self.assertIn("beam is fine", " ".join(p.text for p in reading.read(source)))
        source.write_bytes(b"nothing")
        with self.assertRaises(ConversionError):
            mail.read(source)

    def test_contacts(self):
        source = self.dir / "people.vcf"
        source.write_text(CARDS, "utf-8", newline="")
        ana, jose = contacts.read(source)
        self.assertEqual((ana["Name"], ana["Phone"], ana["Phone 2"], ana["Email"]), ("Ana Rivera", "+1 555 0100", "+1 555 0101", "ana@example.com"))
        self.assertEqual(ana["Notes"], "First line\nSecond, with a comma and a very long tail")
        self.assertEqual(ana["Address"], "12 Main St, Ponce, PR, 00716")
        self.assertEqual((jose["Name"], jose["Phone"]), ("José Peña", "555 0102"))
        self.assertGreater(self.go(source, "xlsx").stat().st_size, 1000)
        self.assertIn("José Peña", self.go(source, "csv").read_text("utf-8-sig"))

    def test_a_calendar(self):
        source = self.dir / "work.ics"
        source.write_text(EVENTS, "utf-8", newline="")
        visit, holiday = json.loads(self.go(source, "json").read_text("utf-8"))
        self.assertEqual((visit["Title"], visit["Start"], visit["Time zone"]), ("Site visit, north", "2026-12-28T09:00:00", "America/Puerto_Rico"))
        self.assertEqual((visit["Organizer"], visit["Description"]), ("Ana: Works", ""))
        self.assertEqual((holiday["All day"], holiday["Start"], holiday["End"], holiday["Repeats"]), ("Yes", "2027-01-01", "2027-01-01", "FREQ=YEARLY"))
        self.assertGreater(self.go(source, "xlsx").stat().st_size, 1000)

    def test_an_empty_list_says_so(self):
        for name in ("a.vcf", "a.ics"):
            (self.dir / name).write_text("nothing", "utf-8")
            with self.assertRaises(ConversionError):
                contacts.read(self.dir / name)

    def test_illustrator(self):
        source = self.dir / "logo.ai"
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((72, 72), "Logo")
            pdf.save(str(source))
        for extension in ("pdf", "svg", "png", "jpg"):
            self.assertGreater(self.go(source, extension).stat().st_size, 200)
        source.write_bytes(b"%!PS-Adobe-3.0\n")
        result = convert(Request(source, self.dir / "b.pdf", Format.AI, Format.PDF))
        self.assertIn("Create PDF Compatible File", result.error)

    def test_the_wheel_offers_them(self):
        self.assertEqual(family(Path("a.msg")), "mail")
        self.assertIn("mail-attachments", {a.id for a in actions_for([self.eml()], Config())})
        for f in (Format.VCF, Format.ICS):
            self.assertIn(Format.XLSX, TARGETS_BY_SOURCE[f])


if __name__ == "__main__":
    unittest.main()
