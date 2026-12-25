import subprocess
import sys
import zipfile
from email.message import EmailMessage
from pathlib import Path

import docx
import openpyxl
import pptx
import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import tests
from alidade.converters import locate_ffmpeg
from tests.samples import create, visio
from tests.test_mail import write_msg

folder = Path(sys.argv[1])
folder.mkdir(parents=True, exist_ok=True)
create(folder, bool(locate_ffmpeg()))
letter = docx.Document()
letter.add_heading("Trip", 0)
letter.add_paragraph("Hello, André")
letter.save(folder / "letter.docx")
book = openpyxl.Workbook()
book.active.append(["a", 1])
book.save(folder / "book.xlsx")
slides = pptx.Presentation()
slides.slides.add_slide(slides.slide_layouts[0]).shapes.title.text = "Trip"
slides.save(folder / "slides.pptx")
with zipfile.ZipFile(folder / "files.zip", "w") as package:
    package.writestr("a.txt", "hello")
mail = EmailMessage()
mail["Subject"], mail["From"], mail["To"] = "Trip", "ana@example.com", "luis@example.com"
mail.set_content("Hello, André")
mail.add_attachment(b"a,b\n1,2\n", "text", "csv", filename="loads.csv")
(folder / "mail.eml").write_bytes(mail.as_bytes())
visio(folder / "plan.vsdx")
write_msg(folder / "report.msg")
(folder / "people.vcf").write_text("BEGIN:VCARD\nVERSION:3.0\nFN:Ana Rivera\nTEL:555 0100\nEND:VCARD\n", "utf-8")
(folder / "dates.ics").write_text("BEGIN:VCALENDAR\nBEGIN:VEVENT\nSUMMARY:Visit\nDTSTART:20261228T090000Z\nEND:VEVENT\nEND:VCALENDAR\n", "utf-8")
with pymupdf.open() as drawing:
    drawing.new_page().insert_text((72, 72), "Logo")
    drawing.save(str(folder / "logo.ai"))
subprocess.run(["tar", "-a", "-cf", "pack.7z", "note.md"], cwd=folder, check=True)
print(*sorted(p.name for p in folder.iterdir()))
