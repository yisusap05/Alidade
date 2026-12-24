import math
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parent.parent
FOLDER = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ.update(APPDATA=FOLDER.name, QT_QPA_PLATFORM="offscreen", QT_QPA_FONTDIR="C:/Windows/Fonts", QT_SCALE_FACTOR="1.5")
sys.path.insert(0, str(ROOT))

import ezdxf
import pymupdf
from openpyxl import Workbook
from PIL import Image, ImageDraw, ImageFilter
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from alidade.config import Config
from alidade.ui import themes
from alidade.ui.main_window import MainWindow
from alidade.ui.styles import sheet
from alidade.ui.wheel import WheelWindow


def photo(target: Path) -> Path:
    w, h = 1800, 1200
    picture = Image.new("RGB", (w, h))
    draw = ImageDraw.Draw(picture)
    for y in range(h):
        t = min(1, y / 760)
        draw.line((0, y, w, y), fill=tuple(round(a + (b - a) * t) for a, b in zip((38, 62, 92), (244, 178, 118))))
    draw.ellipse((1180, 560, 1360, 740), fill=(255, 226, 170))
    picture = picture.filter(ImageFilter.GaussianBlur(5))
    draw = ImageDraw.Draw(picture)
    for base, height, color in ((740, 130, (120, 104, 116)), (780, 90, (78, 80, 96))):
        draw.polygon([(0, h), *((x, base - height * abs(math.sin(x / 260 + base))) for x in range(0, w + 20, 20)), (w, h)], fill=color)
    for y in range(820, h):
        t = (y - 820) / 380
        draw.line((0, y, w, y), fill=tuple(round(a + (b - a) * t) for a, b in zip((196, 146, 112), (30, 48, 66))))
    dark = (24, 32, 42)
    draw.rectangle((0, 800, w, 826), fill=dark)
    for x in (520, 1280):
        draw.rectangle((x - 16, 330, x + 16, 980), fill=dark)
    for left, right in ((-240, 520), (520, 1280), (1280, 2040)):
        cable = [(left + (right - left) * i / 60, 345 + 420 * (1 - (2 * i / 60 - 1) ** 2)) for i in range(61)]
        draw.line(cable, fill=dark, width=9)
        for x, y in cable[2:-2:3]:
            draw.line((x, y, x, 800), fill=dark, width=3)
    picture.save(target, quality=92)
    return target


def report(target: Path, picture: Path) -> Path:
    text = ("The deck is carried by two pairs of cables over a main span of 180 m. Loads follow the usual combinations, "
            "and every figure in this chapter can be traced back to the tables at the end. ") * 3
    ink, soft, copper = (0.12, 0.17, 0.2), (0.4, 0.44, 0.47), (0.72, 0.42, 0.2)
    with pymupdf.open() as pdf:
        for n, title in enumerate(("Riverside Footbridge", "Site and survey", "Loads", "Cables and towers", "Foundations", "Quantities")):
            page = pdf.new_page()
            if not n:
                page.insert_image(pymupdf.Rect(0, 0, 595, 397), filename=str(picture))
                page.insert_text((60, 480), title, fontsize=34, fontname="tibo", color=ink)
                page.insert_text((60, 512), "Structural design report", fontsize=15, fontname="helv", color=soft)
                page.draw_line((60, 536), (150, 536), color=copper, width=2)
                page.insert_text((60, 770), "Revision B", fontsize=11, fontname="helv", color=soft)
                continue
            page.insert_text((60, 92), f"{n}   {title}", fontsize=22, fontname="tibo", color=ink)
            page.draw_line((60, 106), (535, 106), color=copper, width=1)
            page.insert_textbox(pymupdf.Rect(60, 124, 535, 330), text, fontsize=11, fontname="helv", color=ink, lineheight=1.5)
            for i in range(7):
                height = 40 + 130 * abs(math.sin(i * 0.8 + n))
                page.draw_rect(pymupdf.Rect(80 + i * 64, 560 - height, 120 + i * 64, 560), color=None, fill=copper if i == n % 7 else (0.55, 0.63, 0.64))
            page.draw_line((60, 560), (535, 560), color=soft)
            page.insert_textbox(pymupdf.Rect(60, 590, 535, 760), text, fontsize=11, fontname="helv", color=ink, lineheight=1.5)
        pdf.save(target)
    return target


def drawing(target: Path) -> Path:
    document = ezdxf.new("R2018", setup=True)
    model = document.modelspace()
    model.add_lwpolyline([(-60, 0), (240, 0), (240, 4), (-60, 4)], close=True)
    for x in (0, 180):
        model.add_lwpolyline([(x - 3, -30), (x + 3, -30), (x + 2, 62), (x - 2, 62)], close=True)
    for left, right in ((-60, 0), (0, 180), (180, 240)):
        middle, half = ((left + right) / 2, (right - left) / 2) if right - left > 100 else ((left if left < 0 else right), right - left)
        points = [(x, 10 + 50 * ((x - middle) / half) ** 2) for x in range(left, right + 1, 5)]
        model.add_lwpolyline(points)
        for x, y in points[1:-1]:
            model.add_line((x, 4), (x, y))
    model.add_line((-60, -30), (240, -30))
    model.add_linear_dim(base=(0, -48), p1=(0, -30), p2=(180, -30), dimstyle="EZDXF", override={"dimtxt": 7, "dimasz": 5}).render()
    model.add_text("ELEVATION", height=9).set_placement((56, -72))
    document.saveas(target)
    return target


def table(target: Path) -> Path:
    book = Workbook()
    for row in (("Item", "Unit", "Quantity"), ("Concrete C30/37", "m3", 412), ("Reinforcement", "t", 48.6), ("Main cable", "m", 760)):
        book.active.append(row)
    book.save(target)
    return target


def wait(ready, seconds: float = 25) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end and not ready():
        app.processEvents()
        time.sleep(0.01)
    for _ in range(40):
        app.processEvents()
        time.sleep(0.015)


def save(picture: QPixmap, name: str) -> None:
    target = ROOT / "docs" / f"{name}.png"
    target.parent.mkdir(exist_ok=True)
    picture.save(str(target))
    with Image.open(target) as image:
        image.convert("RGB").quantize(256, dither=Image.Dither.FLOYDSTEINBERG).save(target, optimize=True)


def window(theme: str) -> MainWindow:
    config = Config(theme=theme)
    app.setStyleSheet(sheet(themes.use(config)))
    v = MainWindow(config, Mock(hotkey_taken=False))
    v.save_config = lambda: True
    v.resize(1240, 780)
    v.show()
    return v


def wheel(files: list[Path], topic: int) -> QPixmap:
    w = WheelWindow(Config())
    w.open_item(files, with_focus=False)
    w._dragging = False
    wait(lambda: False, 0.4)
    if topic >= 0:
        w.open_topic(topic)
    wait(lambda: False, 0.6)
    picture = w.grab()
    w.close_it()
    return picture


def wheels(files: list[Path]) -> None:
    output = QPixmap(1860, 960)
    p = QPainter(output)
    background = QLinearGradient(0, 0, 1860, 960)
    background.setColorAt(0, QColor("#2b4a52"))
    background.setColorAt(1, QColor("#c99a72"))
    p.fillRect(output.rect(), background)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    for i, topic in enumerate((-1, 0)):
        picture = wheel(files, topic)
        picture.setDevicePixelRatio(1)
        p.drawPixmap(QRectF(i * 930 - 15, 0, 960, 960), picture, QRectF(picture.rect()))
    p.end()
    save(output, "wheel")


app = QApplication([])
folder = Path(FOLDER.name) / "Riverside Footbridge"
folder.mkdir()
bridge = photo(folder / "Bridge.jpg")
pdf, elevation, quantities = report(folder / "Report.pdf", bridge), drawing(folder / "Elevation.dxf"), table(folder / "Quantities.xlsx")
wheels([bridge])

v = window("brass")
page = v.convert_page
page.add_files([pdf, elevation, bridge])
page.strip_view.choose([pdf])
wait(lambda: page.sheets.total == 6 and page.previews._maps[1700], 12)
save(v.grab(), "window")
v.close()

v = window("forest")
v.go_to("Binder")
page = v.built("Binder")
page.add([elevation, quantities, pdf, bridge])
for key, text in (("subtitle", "Final submission"), ("by", "Nora Lind"), ("whom", "City Works")):
    page.fields[key].setText(text)
    page.fields[key].textEdited.emit(text)
wait(lambda: False, 3)
page.fields["title"].deselect()
save(v.grab(), "binder")
v.close()
sys.stdout.flush()
FOLDER.cleanup()
os._exit(0)
