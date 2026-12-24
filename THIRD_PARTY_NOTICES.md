# Third-party notices

Alidade is distributed under GPL-3.0. It includes or uses the following third-party components:

| Component | License | Use |
| --- | --- | --- |
| PySide6 / Qt 6 | LGPL-3.0, GPL-3.0 or commercial | User interface |
| LibreOffice | MPL-2.0 | Office and PDF conversions |
| PyMuPDF | AGPL-3.0 or commercial | PDF rendering, text and table extraction |
| pdf2docx | GPL-3.0 | PDF to DOCX conversion |
| Pillow | HPND | Image conversion |
| python-docx | MIT | Reading and writing DOCX |
| python-pptx | MIT | Writing PPTX |
| openpyxl | MIT | Reading and writing XLSX |
| NumPy | BSD-3-Clause | Image and 3D model processing |
| OpenCV | Apache-2.0 | QR reading and image effects |
| lxml | BSD-3-Clause | Reading XML and HTML |
| fontTools | MIT | Font conversion |
| pillow-heif (libheif, libde265, x265) | BSD-3-Clause; LGPL-3.0; GPL-2.0 | HEIC photos |
| rawpy (LibRaw) | MIT; LGPL-2.1 or CDDL-1.0 | Camera RAW |
| ezdxf | MIT | DXF drawings |
| LibreDWG | GPL-3.0-or-later ([source](https://github.com/LibreDWG/libredwg/releases/tag/0.14)) | Opening DWG without AutoCAD |
| Brotli | MIT | WOFF2 fonts |
| pywin32 | PSF | Fallback to Microsoft Office |
| FFmpeg | GPL-3.0 (essentials build from gyan.dev) | Audio and video |
| Pandoc | GPL-2.0-or-later | Markup and EPUB |
| Real-ESRGAN (`realesr-general-x4v3`, Xintao Wang) | BSD-3-Clause | Image upscaling; weights converted to ONNX with `dev_tools/make_upscale_model.py` |
| IS-Net (`isnet-general-use`, Xuebin Qin; ONNX from rembg) | Apache-2.0; MIT | Background removal |
| whisper.cpp and Whisper model `base` (OpenAI) | MIT | Speech to text |

LibreOffice, FFmpeg, Pandoc, LibreDWG, IS-Net and Whisper are downloaded on demand from the Engines page and installed in `%APPDATA%\Alidade\engines\`. Each project keeps its own license and copyright notices.
