from __future__ import annotations

import json
import struct
from pathlib import Path

import numpy as np
import pymupdf
from PIL import Image, ImageDraw

from alidade.tools import data, image, media, models3d
from alidade.processes import run_action

TEXT = "The sales report says that the company sells more in the summer months, André."
SRT = "1\n00:00:01,000 --> 00:00:02,500\nHello <i>world</i>\n\n2\n00:00:06,000 --> 00:00:07,000\nSecond line\nin two pieces, André\n"


def dng(target: Path) -> Path:
    height, width = 240, 320
    y, x = np.mgrid[0:height, 0:width]
    left = x < width // 2
    channel = (y % 2) + (x % 2)
    raw_data = np.where(channel == 0, np.where(left, 50000, 3000), np.where(channel == 2, np.where(left, 3000, 50000), 6000))
    pixels = raw_data.astype("<u2").tobytes()

    def r(*values: float) -> bytes:
        return b"".join(struct.pack("<ii", int(v * 10000), 10000) for v in values)

    fields = [
        (254, 4, 1, struct.pack("<I", 0)), (256, 4, 1, struct.pack("<I", width)), (257, 4, 1, struct.pack("<I", height)),
        (258, 3, 1, struct.pack("<H", 16)), (259, 3, 1, struct.pack("<H", 1)), (262, 3, 1, struct.pack("<H", 32803)),
        (271, 2, 6, b"Sample"[:5] + b"\0"), (272, 2, 5, b"Test\0"), (273, 4, 1, None), (274, 3, 1, struct.pack("<H", 1)),
        (277, 3, 1, struct.pack("<H", 1)), (278, 4, 1, struct.pack("<I", height)), (279, 4, 1, struct.pack("<I", len(pixels))),
        (284, 3, 1, struct.pack("<H", 1)), (33421, 3, 2, struct.pack("<HH", 2, 2)), (33422, 1, 4, bytes([0, 1, 1, 2])),
        (50706, 1, 4, bytes([1, 4, 0, 0])), (50707, 1, 4, bytes([1, 1, 0, 0])), (50708, 2, 5, b"Test\0"),
        (50717, 4, 1, struct.pack("<I", 65535)),
        (50721, 10, 9, r(3.2406, -1.5372, -0.4986, -0.9689, 1.8758, 0.0415, 0.0557, -0.2040, 1.0570)),
        (50728, 5, 3, r(1, 1, 1)), (50778, 3, 1, struct.pack("<H", 21)),
    ]
    extra = 8 + 2 + 12 * len(fields) + 4
    block = b"".join(d for *_x, d in fields if d and len(d) > 4)
    table, separately = b"", b""
    for label, kind, amount, datum_value in fields:
        if datum_value is None:
            datum_value = struct.pack("<I", extra + len(block))
        if len(datum_value) > 4:
            value, separately = struct.pack("<I", extra + len(separately)), separately + datum_value
        else:
            value = datum_value.ljust(4, b"\0")
        table += struct.pack("<HHI", label, kind, amount) + value
    target.write_bytes(b"II*\0" + struct.pack("<IH", 8, len(fields)) + table + b"\0" * 4 + separately + pixels)
    return target


def plan(target: Path) -> Path:
    import ezdxf

    document = ezdxf.new("R2018", setup=True)
    model = document.modelspace()
    document.layers.add("WALLS", color=1)
    model.add_lwpolyline([(0, 0), (12, 0), (12, 8), (0, 8)], close=True, dxfattribs={"layer": "WALLS"})
    model.add_circle((6, 4), 1.5)
    model.add_text("CAFÉ 24 m²", height=0.6).set_placement((1, 6))
    model.add_linear_dim(base=(0, -1.5), p1=(0, 0), p2=(12, 0)).render()
    sheet = document.layout("Layout1")
    sheet.page_setup(size=(297, 210), margins=(10, 10, 10, 10))
    sheet.add_viewport(center=(130, 95), size=(240, 170), view_center_point=(6, 4), view_height=12)
    sheet.add_text("GROUND FLOOR", height=6).set_placement((10, 5))
    document.saveas(target)
    return target


def create(folder: Path, with_average: bool = True) -> dict[str, Path]:
    m: dict[str, Path] = {}

    def path(name: str) -> Path:
        m[name.rpartition(".")[0]] = folder / name
        return folder / name

    y, x = np.mgrid[0:300, 0:400]
    photo = Image.fromarray(np.dstack([x * 255 // 400, y * 255 // 300, (x + y) % 256]).astype(np.uint8))
    ImageDraw.Draw(photo).ellipse((120, 70, 280, 230), fill=(240, 60, 40))
    exif = Image.Exif()
    exif[0x010F] = "SecretCamera"
    photo.save(path("photo.jpg"), quality=95, exif=exif)
    logo = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
    ImageDraw.Draw(logo).ellipse((30, 30, 170, 170), fill=(20, 120, 255, 255))
    logo.save(path("logo.png"))
    frames_list = [Image.new("RGB", (80, 60), c) for c in ("red", "green", "blue")]
    frames_list[0].save(path("anim.gif"), save_all=True, append_images=frames_list[1:], duration=200, loop=0)

    photo.save(path("phone.heic"), quality=85, exif=exif)
    dng(path("camera.dng"))
    plan(path("drawing.dxf"))

    with pymupdf.open() as pdf:
        for n in range(3):
            page = pdf.new_page()
            page.insert_text((72, 90), f"Chapter {n + 1}", fontsize=26)
            page.insert_text((72, 140), TEXT, fontsize=11)
            if n == 0:
                page.insert_image(pymupdf.Rect(72, 200, 372, 425), filename=str(m["photo"]))
        pdf.save(path("doc.pdf"))
    path("note.md").write_text(f"# Résumé\n\n{TEXT}\n\n- one\n- two\n", encoding="utf-8")
    path("page.html").write_text(f"<html><head><title>t</title></head><body><h1>Hello</h1><p>{TEXT}</p></body></html>", encoding="utf-8")
    path("link.txt").write_text("https://example.com/café", encoding="utf-8")
    path("code.py").write_text('def greet(name):\n    # comment\n    return f"Hello {name}" * 2\n', encoding="utf-8")
    path("table.csv").write_text("id;name;price;zip\n1;Ñu;3.5;08001\n2;O'Neil;4;=1+1\n", encoding="utf-8")
    path("data.json").write_text(json.dumps({"clients": [{"id": 1, "n": "Ana", "tags": ["a", "b"]}, {"id": 2, "n": None}], "version": "1.0"}), encoding="utf-8")
    data.convert(m["table"], path("base.sqlite"))
    path("subs.srt").write_text(SRT, encoding="utf-8")
    path("places.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {"name": "Sun & Moon"}, "geometry": {"type": "Point", "coordinates": [-3.7, 40.4]}},
        {"type": "Feature", "properties": {"name": "Route"}, "geometry": {"type": "MultiLineString", "coordinates": [[[0, 1, 5], [2, 3, 6]], [[4, 5], [6, 7]]]}},
        {"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [0, 1], [1, 1], [0, 0]]]}}]}), encoding="utf-8")
    v = np.array([[0, 0, 0], [10, 0, 0], [0, 10, 0], [0, 0, 10]], dtype=float)
    f = np.array([[0, 2, 1], [0, 1, 3], [1, 2, 3], [0, 3, 2]])
    models3d.write((v, f), path("tetra.stl"))

    if with_average:
        ff = media._ffmpeg()
        for name, args in {
            "video.mp4": ["-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=3", "-f", "lavfi", "-i", "sine=440:d=3", "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac"],
            "voice.wav": ["-f", "lavfi", "-i", "aevalsrc='if(between(t,1,3),0,0.5*sin(880*t))':d=4"],
        }.items():
            r = run_action([ff, "-y", "-loglevel", "error", *args, str(path(name))])
            assert r.returncode == 0, r.stderr
    return m


def visio(path: Path) -> None:
    import zipfile

    core, office = "http://schemas.openxmlformats.org", "http://schemas.microsoft.com/office/visio/2012/main"
    links = lambda *rows: (f'<Relationships xmlns="{core}/package/2006/relationships">'
                           + "".join(f'<Relationship Id="rId{n}" Type="http://schemas.microsoft.com/visio/2010/relationships/{kind}" Target="{target}"/>'
                                     for n, (kind, target) in enumerate(rows, 1)) + "</Relationships>")
    cells = lambda **values: "".join(f'<Cell N="{k}" V="{v}"/>' for k, v in values.items())
    geometry = "".join(f'<Row T="{kind}" IX="{n}">{cells(X=x, Y=y)}</Row>'
                       for n, (kind, x, y) in enumerate((("MoveTo", 0, 0), ("LineTo", 3, 0), ("LineTo", 3, 1), ("LineTo", 0, 1), ("LineTo", 0, 0)), 1))
    shape = (f'<Shape ID="1" Type="Shape">{cells(PinX=4, PinY=6, Width=3, Height=1, LocPinX=1.5, LocPinY=0.5, LineWeight=0.02)}'
             f'<Section N="Geometry" IX="0">{cells(NoFill=0, NoLine=0)}{geometry}</Section><Text>Pump station</Text></Shape>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        kinds = (("/visio/document.xml", "drawing.main"), ("/visio/pages/pages.xml", "pages"), ("/visio/pages/page1.xml", "page"))
        z.writestr("[Content_Types].xml", f'<Types xmlns="{core}/package/2006/content-types"><Default Extension="rels" ContentType="application/'
                   'vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
                   + "".join(f'<Override PartName="{part}" ContentType="application/vnd.ms-visio.{kind}+xml"/>' for part, kind in kinds) + "</Types>")
        z.writestr("_rels/.rels", links(("document", "visio/document.xml")))
        z.writestr("visio/document.xml", f'<VisioDocument xmlns="{office}"/>')
        z.writestr("visio/_rels/document.xml.rels", links(("pages", "pages/pages.xml")))
        z.writestr("visio/pages/pages.xml", f'<Pages xmlns="{office}" xmlns:r="{core}/officeDocument/2006/relationships"><Page ID="0" Name="One">'
                   f'<PageSheet>{cells(PageWidth=8.5, PageHeight=11)}</PageSheet><Rel r:id="rId1"/></Page></Pages>')
        z.writestr("visio/pages/_rels/pages.xml.rels", links(("page", "page1.xml")))
        z.writestr("visio/pages/page1.xml", f'<PageContents xmlns="{office}"><Shapes>{shape}</Shapes></PageContents>')
