from __future__ import annotations

import io
from pathlib import Path

from ..processes import ConversionError


def prepare(image):
    import numpy as np
    from PIL import Image

    if image.mode in ("RGBA", "LA") and np.asarray(image.convert("RGBA"))[..., 3].min() < 250:
        rgba = image.convert("RGBA")
    else:
        gray = np.asarray(image.convert("L"), dtype=np.float32)
        paper, ink = float(np.percentile(gray, 85)), float(np.percentile(gray, 1))
        if paper - ink < 25:
            raise ConversionError("The signature can't be told apart from the paper: take the photo with more light.")
        alpha = np.clip((paper - 0.25 * (paper - ink) - gray) / (0.4 * (paper - ink)), 0, 1)
        rgb = np.asarray(image.convert("RGB"))
        rgba = Image.fromarray(np.dstack([rgb, (alpha * 255).astype(np.uint8)]))
    box = rgba.getchannel("A").point(lambda a: 255 if a > 40 else 0).getbbox()
    if box is None:
        raise ConversionError("The signature image is empty.")
    return rgba.crop(box)


def sign(source: Path, target: Path, seals: list[dict]) -> Path:
    import pymupdf

    from .pdf import _open_pdf

    if not seals:
        raise ConversionError("You haven't placed any signature.")
    with _open_pdf(source) as document:
        if document.get_sigflags() > 0:
            raise ConversionError("This PDF already has a digital signature, and changing the file would invalidate it.")
        for seal in seals:
            pages = range(document.page_count) if seal["page"] < 0 else (seal["page"],)
            reference = 0
            for n in pages:
                page = document[n]
                box = pymupdf.Rect(seal["box"]) * page.derotation_matrix
                box.normalize()
                arguments = {"xref": reference} if reference else {"stream": seal["png"]}
                reference = page.insert_image(box, keep_proportion=True, overlay=True, rotate=-page.rotation % 360, **arguments)
        document.save(str(target), garbage=3, deflate=True)
    return target


def png(image) -> bytes:
    memory = io.BytesIO()
    image.save(memory, "PNG")
    return memory.getvalue()
