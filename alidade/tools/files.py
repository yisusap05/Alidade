from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

from ..processes import ConversionError, run_action, current_task

EXTENSIONS = {"zip", "7z", "rar", "tar", "gz", "tgz", "bz2", "xz", "zst", "iso", "cab", "jar", "cbz", "cbr"}


def _tar() -> str:
    path = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "tar.exe"
    if not path.is_file():
        raise ConversionError("This version of Windows doesn't include the extractor needed.")
    return str(path)


def _can_say(name: object) -> bool:
    try:
        str(name).encode("mbcs", "strict")
    except UnicodeEncodeError:
        return False
    return True


def compress(sources: list[Path], target: Path) -> Path:
    files: list[tuple[Path, str]] = []
    used_ones: set[str] = set()
    for path in sources:
        base = path.name
        n = 2
        while base.lower() in used_ones:
            base = f"{path.stem} ({n}){path.suffix}"
            n += 1
        used_ones.add(base.lower())
        if path.is_dir():
            files += [(p, f"{base}/{p.relative_to(path).as_posix()}") for p in path.rglob("*") if p.is_file()]
        else:
            files.append((path, base))
    if not files:
        raise ConversionError("There are no files to compress.")
    if target.suffix.lower() == ".7z":
        if len(used_ones) != len({r.name.lower() for r in sources}):
            raise ConversionError("Some files have the same name: use ZIP, which numbers them.")
        parts = [t for r in sources for t in ("-C", str(r.parent.resolve()), f"./{r.name}")]
        if not all(_can_say(path) and _can_say(name) for path, name in files):
            raise ConversionError("7Z doesn't work with emojis or other alphabets in the names: use ZIP.")
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".alidade-") as tmp:
            _run_it([_tar(), "-a", "-cf", "a.7z", *parts], tmp)
            os.replace(Path(tmp) / "a.7z", target)
        return target
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as package:
        for n, (path, name) in enumerate(files, start=1):
            current_task().verify()
            package.write(path, name)
            current_task().progress(n / len(files))
    return target


def extract(source: Path, folder: Path) -> Path:
    folder.mkdir(parents=True)
    if zipfile.is_zipfile(source):
        with zipfile.ZipFile(source) as package:
            if any(m.flag_bits & 1 for m in package.infolist()):
                raise ConversionError(f"{source.name} is password-protected.")
            if not all(_can_say(m.filename) for m in package.infolist()):
                return _extract_zip(package, folder)
    with tempfile.TemporaryDirectory(dir=folder.parent, prefix=".alidade-") as tmp:
        if not _can_say(source.resolve()):
            link = Path(tmp) / f"a{source.suffix}"
            try:
                os.link(source, link)
            except OSError:
                shutil.copyfile(source, link)
            source = Path("..", Path(tmp).name, link.name)
        else:
            source = source.resolve()
        _run_it([_tar(), "-xf", str(source)], str(folder))
    if not any(folder.iterdir()):
        raise ConversionError("The compressed file is empty.")
    return folder


def _extract_zip(package: zipfile.ZipFile, folder: Path) -> Path:
    for n, m in enumerate(parts := package.infolist(), start=1):
        current_task().verify()
        if ".." in re.split(r"[\\/]", m.filename) or m.filename.startswith(("/", "\\")) or ":" in m.filename:
            raise ConversionError("The compressed file tries to write outside its folder.")
        package.extract(m, folder)
        current_task().progress(n / len(parts))
    return folder


def _run_it(command: list[str], cwd: str) -> None:
    try:
        process = run_action(command, timeout=3600, cwd=cwd)
    except subprocess.TimeoutExpired as e:
        raise ConversionError("It took too long.") from e
    if process.returncode != 0:
        detail = process.stderr.strip().splitlines()
        raise ConversionError("Couldn't process it: " + (detail[-1] if detail else "damaged file."))


def fingerprint(sources: list[Path], target: Path) -> Path:
    lines = []
    listed = [(path, path.name) for path in sources if path.is_file()]
    for folder in (p for p in sources if p.is_dir()):
        listed += [(p, f"{folder.name}/{p.relative_to(folder).as_posix()}") for p in sorted(folder.rglob("*")) if p.is_file()]
    for path, name in listed:
        current_task().verify()
        with path.open("rb") as file:
            lines.append(f"{hashlib.file_digest(file, 'sha256').hexdigest()} *{name}\n")
    if not lines:
        raise ConversionError("There are no files.")
    target.write_text("".join(lines), encoding="utf-8", newline="\n")
    return target
