import hashlib
import py_compile
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, copy_metadata
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo)

ICON = "alidade/resources/alidade.ico"
ROOT = Path(SPECPATH)
VERSION = (ROOT / "alidade/__init__.py").read_text("utf-8").split('"')[1]
_numbers = tuple(int(n) for n in VERSION.split(".")) + (0,)
DETAILS = VSVersionInfo(
    ffi=FixedFileInfo(filevers=_numbers, prodvers=_numbers),
    kids=[StringFileInfo([StringTable("040904B0", [StringStruct(k, v) for k, v in {
        "ProductName": "Alidade", "FileDescription": "Alidade", "FileVersion": VERSION, "ProductVersion": VERSION,
        "OriginalFilename": "Alidade.exe", "LegalCopyright": "GPL-3.0"}.items()])]),
        VarFileInfo([VarStruct("Translation", [1033, 1200])])])
RESOURCES = ["arrow.png", "mark.png", "mark_dark.png"]
if (ROOT / "alidade/resources/upscale.onnx").is_file():
    RESOURCES.append("upscale.onnx")
else:
    print("WARNING: upscale.onnx is missing (dev_tools/make_upscale_model.py); Upscale won't show in the wheel.")
MODULES = [
    ".".join(f.relative_to(ROOT).with_suffix("").parts)
    for f in (ROOT / "alidade").rglob("*.py")
    if f.name != "__init__.py"
]

a = Analysis(
    ["main.py"],
    datas=[(ICON, "alidade/resources"), *((f"alidade/resources/{n}", "alidade/resources") for n in RESOURCES)]
    + collect_data_files("ezdxf")
    + [item for package in ("pillow", "pymupdf", "pdf2docx") for item in copy_metadata(package)],
    hiddenimports=MODULES
    + ["pythoncom", "win32api", "win32timezone", "win32com.client", "win32com.shell.shell", "lxml.etree", "cv2",
       "brotli", "rawpy", "pillow_heif"],
    excludes=["tkinter", "PySide6.QtWebEngineCore", "PySide6.QtQml", "PySide6.QtQuick"],
)
UNUSED = ("opencv_videoio_ffmpeg", "opengl32sw", "qt6quick", "qt6qml", "qt6virtualkeyboard", "qt6pdf")
a.binaries = [b for b in a.binaries if not any(s in b[0].lower() for s in UNUSED)]
a.datas = [d for d in a.datas if "pyside6/translations" not in d[0].lower().replace("\\", "/")]
own_code = [m for m in a.pure if m[0].split(".")[0] == "alidade"]
a.pure = [m for m in a.pure if m[0].split(".")[0] != "alidade"]
for _, source, _ in own_code:
    name = Path(source).resolve().relative_to(ROOT).with_suffix(".pyc")
    compiled = Path(workpath) / "own" / name
    py_compile.compile(source, str(compiled), str(name.with_suffix(".py")), doraise=True,
                       invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
    a.datas.append((str(name), str(compiled), "DATA"))
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    exclude_binaries=True,
    append_pkg=False,
    name="Alidade",
    console=False,
    icon=ICON,
    version=DETAILS,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Alidade")

built = Path(DISTPATH) / "Alidade"
fingerprint = hashlib.sha256()
for file in sorted(built.rglob("*"), key=lambda f: f.relative_to(built).as_posix()):
    name = file.relative_to(built).as_posix()
    if file.is_file() and name != "Alidade.exe" and (not name.startswith("_internal/alidade/") or name.endswith(".onnx")):
        fingerprint.update(f"{name}\0{hashlib.sha256(file.read_bytes()).hexdigest()}\n".encode())
(built / "_internal" / "libraries.txt").write_text(fingerprint.hexdigest()[:16], "ascii")
print("Libraries:", fingerprint.hexdigest()[:16])
