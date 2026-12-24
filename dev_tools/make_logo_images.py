import io
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PIL import Image
from PySide6.QtCore import QBuffer, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter
from PySide6.QtWidgets import QApplication

from alidade import SLOGAN
from alidade.ui import logo

BACKGROUND, LIGHT, SOFT = "#11110F", "#F4EFE3", "#A39D8F"


def tile(p: QPainter, center: QPointF, side: float) -> None:
    p.save()
    p.translate(center - QPointF(side / 2, side / 2))
    logo.paint(p, side)
    p.restore()


def icon_file(target: Path) -> None:
    pictures = []
    for side in logo.SIZES:
        data = QBuffer()
        data.open(QBuffer.OpenModeFlag.WriteOnly)
        logo.picture(side).save(data, "PNG")
        pictures.append(Image.open(io.BytesIO(bytes(data.data()))).convert("RGBA"))
    pictures[-1].save(target, "ICO", sizes=[(s, s) for s in logo.SIZES], append_images=pictures[:-1])


def canvas(width: int, height: int, scale: int) -> tuple[QImage, QPainter]:
    image = QImage(width * scale, height * scale, QImage.Format.Format_RGB32)
    image.fill(QColor(BACKGROUND))
    p = QPainter(image)
    p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
    p.scale(scale, scale)
    return image, p


def letter(p: QPainter, size_value: float, color: str) -> None:
    font = QFont()
    font.setFamilies(["Sitka Heading", "Georgia"])
    font.setPixelSize(round(size_value))
    p.setFont(font)
    p.setPen(QColor(color))


def main() -> None:
    app = QApplication([])
    icon_file(ROOT / "alidade/resources/alidade.ico")
    logo.picture(256).save(str(ROOT / "dev_tools/logo.png"))
    for scale in (1, 2):
        large, p = canvas(164, 314, scale)
        tile(p, QPointF(82, 112), 92)
        letter(p, 27, LIGHT)
        p.drawText(QRectF(0, 168, 164, 40), Qt.AlignmentFlag.AlignCenter, "Alidade")
        letter(p, 11, SOFT)
        assert QFontMetricsF(p.font()).horizontalAdvance(SLOGAN) < 160
        p.drawText(QRectF(0, 206, 164, 20), Qt.AlignmentFlag.AlignCenter, SLOGAN)
        p.end()
        large.save(str(ROOT / f"dev_tools/installer_{164 * scale}.png"))
        small_one, p = canvas(58, 58, scale)
        tile(p, QPointF(29, 29), 50)
        p.end()
        small_one.save(str(ROOT / f"dev_tools/installer_{58 * scale}.png"))
    del app


if __name__ == "__main__":
    main()
