from __future__ import annotations

import bz2
import lzma
import os
import struct
import zlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from ..processes import ConversionError, current_task

_CHUNK = 1 << 20
_MARK = b"7z\xbc\xaf\x27\x1c"
_LARGEST_HEADER = 256_000_000
_EPOCH = 11_644_473_600
_BRANCHES = {
    "03030103": lzma.FILTER_X86, "04": lzma.FILTER_X86, "03030205": lzma.FILTER_POWERPC, "05": lzma.FILTER_POWERPC,
    "03030501": lzma.FILTER_ARM, "07": lzma.FILTER_ARM, "03030701": lzma.FILTER_ARMTHUMB, "08": lzma.FILTER_ARMTHUMB,
    "03030805": lzma.FILTER_SPARC, "09": lzma.FILTER_SPARC,
}


class Unsupported(ConversionError):
    pass


class _Reader:
    def __init__(self, data: bytes) -> None:
        self.data, self.at = data, 0

    def take(self, size: int) -> bytes:
        if size < 0 or self.at + size > len(self.data):
            raise ConversionError("The compressed file is damaged.")
        self.at += size
        return self.data[self.at - size:self.at]

    def byte(self) -> int:
        return self.take(1)[0]

    def number(self) -> int:
        first, mask, value = self.byte(), 0x80, 0
        for i in range(8):
            if not first & mask:
                return value | (first & (mask - 1)) << (8 * i)
            value |= self.byte() << (8 * i)
            mask >>= 1
        return value

    def count(self) -> int:
        value = self.number()
        if value > len(self.data) * 64:
            raise ConversionError("The compressed file is damaged.")
        return value

    def bits(self, size: int) -> list[bool]:
        data = self.take((size + 7) // 8)
        return [bool(data[i // 8] & 0x80 >> i % 8) for i in range(size)]

    def bits_or_all(self, size: int) -> list[bool]:
        return [True] * size if self.byte() else self.bits(size)

    def sums(self, size: int) -> list[int | None]:
        return [struct.unpack("<I", self.take(4))[0] if there else None for there in self.bits_or_all(size)]


@dataclass
class _Coder:
    method: str
    inputs: int
    outputs: int
    options: bytes


@dataclass
class _Folder:
    coders: list[_Coder]
    pairs: dict[int, int]
    packed: list[int]
    sizes: list[int] = field(default_factory=list)
    crc: int | None = None
    parts: list[tuple[int, int | None]] = field(default_factory=list)

    def steps(self) -> list[tuple[_Coder, int]]:
        if any(c.method == "06f10701" for c in self.coders):
            raise ConversionError("The compressed file is password-protected.")
        if len(self.packed) != 1 or any(c.inputs != 1 or c.outputs != 1 for c in self.coders):
            raise Unsupported("This kind of 7Z can't be opened here. Open it with 7-Zip.")
        fed_by = {out: into for into, out in self.pairs.items()}
        at, steps = self.packed[0], []
        while at is not None and len(steps) < len(self.coders):
            steps.append((self.coders[at], self.sizes[at]))
            at = fed_by.get(at)
        return steps


def _folder(r: _Reader) -> _Folder:
    coders = []
    for _ in range(r.count()):
        flag = r.byte()
        method = r.take(flag & 15).hex()
        inputs, outputs = (r.count(), r.count()) if flag & 0x10 else (1, 1)
        coders.append(_Coder(method, inputs, outputs, r.take(r.count()) if flag & 0x20 else b""))
    entries, exits = sum(c.inputs for c in coders), sum(c.outputs for c in coders)
    pairs = {}
    for _ in range(exits - 1):
        into = r.count()
        pairs[into] = r.count()
    missing = entries - len(pairs)
    packed = [i for i in range(entries) if i not in pairs] if missing == 1 else [r.count() for _ in range(missing)]
    return _Folder(coders, pairs, packed)


def _streams(r: _Reader) -> tuple[int, list[int], list[_Folder]]:
    start, packs, folders = 0, [], []
    while (kind := r.byte()) != 0:
        if kind == 6:
            start, total = r.number(), r.count()
            while (inner := r.byte()) != 0:
                if inner == 9:
                    packs = [r.number() for _ in range(total)]
                elif inner == 10:
                    r.sums(total)
                else:
                    raise ConversionError("The compressed file is damaged.")
        elif kind == 7:
            while (inner := r.byte()) != 0:
                if inner == 11:
                    total = r.count()
                    if r.byte():
                        raise ConversionError("The compressed file is damaged.")
                    folders = [_folder(r) for _ in range(total)]
                elif inner == 12:
                    for f in folders:
                        f.sizes = [r.number() for _ in range(sum(c.outputs for c in f.coders))]
                elif inner == 10:
                    for f, crc in zip(folders, r.sums(len(folders))):
                        f.crc = crc
            for f in folders:
                f.parts = [(_size(f), f.crc)]
        elif kind == 8:
            _parts(r, folders)
        else:
            raise ConversionError("The compressed file is damaged.")
    return start, packs, folders


def _size(f: _Folder) -> int:
    last = [i for i in range(len(f.sizes)) if i not in f.pairs.values()]
    if not last:
        raise ConversionError("The compressed file is damaged.")
    return f.sizes[last[0]]


def _parts(r: _Reader, folders: list[_Folder]) -> None:
    counts = [1] * len(folders)
    kind = r.byte()
    if kind == 13:
        counts = [r.count() for _ in folders]
        kind = r.byte()
    sizes = []
    for f, n in zip(folders, counts):
        listed = [r.number() for _ in range(n - 1)] if kind == 9 else []
        sizes.append(listed + [_size(f) - sum(listed)] if n else [])
    if kind == 9:
        kind = r.byte()
    unknown = sum(n for f, n in zip(folders, counts) if n != 1 or f.crc is None)
    found: list[int | None] = [None] * unknown
    while kind != 0:
        if kind != 10:
            raise ConversionError("The compressed file is damaged.")
        found = r.sums(unknown)
        kind = r.byte()
    crcs = iter(found)
    for f, n, there in zip(folders, counts, sizes):
        f.parts = [(size, f.crc if n == 1 and f.crc is not None else next(crcs)) for size in there]
        if any(size < 0 for size, _ in f.parts):
            raise ConversionError("The compressed file is damaged.")


def _in_chunks(decoder: lzma.LZMADecompressor | bz2.BZ2Decompressor, chunks: Iterator[bytes]) -> Iterator[bytes]:
    for chunk in chunks:
        while not decoder.eof:
            out = decoder.decompress(chunk, _CHUNK)
            chunk = b""
            if out:
                yield out
            if decoder.needs_input or not out:
                break


def _inflate(chunks: Iterator[bytes]) -> Iterator[bytes]:
    decoder = zlib.decompressobj(-15)
    for chunk in chunks:
        while chunk:
            yield decoder.decompress(chunk, _CHUNK)
            chunk = decoder.unconsumed_tail
    yield decoder.flush()


def _as_lzma2(chunks: Iterator[bytes]) -> Iterator[bytes]:
    first = True
    for chunk in chunks:
        for i in range(0, len(chunk), 65536):
            piece = chunk[i:i + 65536]
            yield (b"\1" if first else b"\2") + struct.pack(">H", len(piece) - 1) + piece
            first = False
    yield b"\0"


def _raw(chunks: Iterator[bytes], *filters: dict) -> Iterator[bytes]:
    return _in_chunks(lzma.LZMADecompressor(lzma.FORMAT_RAW, filters=list(filters)), chunks)


def _decode(coder: _Coder, chunks: Iterator[bytes]) -> Iterator[bytes]:
    method, options = coder.method, coder.options
    plain = {"id": lzma.FILTER_LZMA2, "dict_size": 1 << 16}
    if method == "00":
        return chunks
    if method == "030101" and len(options) >= 5 and options[0] < 225:
        rest, lc = divmod(options[0], 9)
        pb, lp = divmod(rest, 5)
        return _raw(chunks, {"id": lzma.FILTER_LZMA1, "lc": lc, "lp": lp, "pb": pb, "dict_size": max(4096, struct.unpack("<I", options[1:5])[0])})
    if method == "21" and options and options[0] <= 40:
        size = 0xFFFFFFFF if options[0] == 40 else (2 | options[0] & 1) << options[0] // 2 + 11
        return _raw(chunks, {"id": lzma.FILTER_LZMA2, "dict_size": size})
    if method in _BRANCHES:
        return _raw(_as_lzma2(chunks), {"id": _BRANCHES[method]}, plain)
    if method == "03":
        return _raw(_as_lzma2(chunks), {"id": lzma.FILTER_DELTA, "dist": (options[0] if options else 0) + 1}, plain)
    if method == "040108":
        return _inflate(chunks)
    if method == "040202":
        return _in_chunks(bz2.BZ2Decompressor(), chunks)
    raise Unsupported("This kind of 7Z can't be opened here. Open it with 7-Zip.")


def _cut(chunks: Iterator[bytes], size: int) -> Iterator[bytes]:
    for chunk in chunks:
        yield chunk[:size]
        size -= len(chunk)
        if size <= 0:
            return


class _Content:
    def __init__(self, file, start: int, size: int, folder: _Folder) -> None:
        def source() -> Iterator[bytes]:
            at, end = start, start + size
            while at < end:
                file.seek(at)
                chunk = file.read(min(_CHUNK, end - at))
                if not chunk:
                    raise ConversionError("The compressed file is cut short.")
                at += len(chunk)
                yield chunk

        self._chunks: Iterator[bytes] = source()
        for coder, out in folder.steps():
            self._chunks = _cut(_decode(coder, self._chunks), out)
        self._left = b""

    def read(self, size: int, crc: int | None) -> Iterator[bytes]:
        real = 0
        while size:
            piece = self._left or next(self._chunks, None)
            if piece is None:
                raise ConversionError("The compressed file is damaged.")
            self._left, piece = piece[size:], piece[:size]
            size -= len(piece)
            real = zlib.crc32(piece, real)
            yield piece
        if crc is not None and real != crc:
            raise ConversionError("The compressed file is damaged.")


@dataclass
class _Item:
    name: str = ""
    has_data: bool = True
    is_file: bool = True
    moment: int = 0
    attributes: int = 0


def _items(r: _Reader) -> list[_Item]:
    items = [_Item() for _ in range(r.count())]
    while (kind := r.number()) != 0:
        inside = _Reader(r.take(r.number()))
        if kind == 14:
            for item, empty in zip(items, inside.bits(len(items))):
                item.has_data, item.is_file = not empty, not empty
        elif kind in (15, 16):
            empties = [i for i in items if not i.has_data]
            for item, there in zip(empties, inside.bits(len(empties))):
                if kind == 15:
                    item.is_file = there
        elif kind in (17, 20, 21):
            there = [True] * len(items) if kind == 17 else inside.bits_or_all(len(items))
            if inside.byte():
                raise ConversionError("The compressed file is damaged.")
            if kind == 17:
                names = inside.take(len(inside.data) - inside.at).decode("utf-16-le", "replace").split("\0")
                for item, name in zip(items, names):
                    item.name = name
                continue
            for item in (i for i, yes in zip(items, there) if yes):
                if kind == 20:
                    item.moment = struct.unpack("<Q", inside.take(8))[0]
                else:
                    item.attributes = struct.unpack("<I", inside.take(4))[0]
    return items


def _open(file) -> tuple[int, list[int], list[_Folder], list[_Item]]:
    head = file.read(32)
    if len(head) < 32 or head[:6] != _MARK:
        raise ConversionError("It isn't a 7Z file, or it's damaged.")
    at, size, crc = struct.unpack("<QQI", head[12:32])
    if not size:
        return 32, [], [], []
    if size > _LARGEST_HEADER:
        raise ConversionError("The compressed file is damaged.")
    file.seek(32 + at)
    header = file.read(size)
    if zlib.crc32(header) != crc:
        raise ConversionError("The compressed file is damaged.")
    r = _Reader(header)
    kind = r.byte()
    while kind == 23:
        start, packs, folders = _streams(r)
        if len(folders) != 1 or not packs or _size(folders[0]) > _LARGEST_HEADER:
            raise ConversionError("The compressed file is damaged.")
        content = _Content(file, 32 + start, packs[0], folders[0])
        r = _Reader(b"".join(content.read(_size(folders[0]), folders[0].crc)))
        kind = r.byte()
    start, packs, folders, items = 0, [], [], []
    while kind == 1 and (part := r.byte()) != 0:
        if part == 4:
            start, packs, folders = _streams(r)
        elif part == 5:
            items = _items(r)
        elif part == 2:
            while (inner := r.number()) != 0:
                r.take(r.number())
        else:
            raise Unsupported("This kind of 7Z can't be opened here. Open it with 7-Zip.")
    return 32 + start, packs, folders, items


def _inside(folder: Path, name: str) -> Path:
    pieces = name.replace("\\", "/").split("/")
    if ".." in pieces or name.startswith(("/", "\\")) or ":" in name:
        raise ConversionError("The compressed file tries to write outside its folder.")
    return folder.joinpath(*(p for p in pieces if p not in ("", ".")))


def extract(source: Path, folder: Path) -> None:
    try:
        _extract(source, folder)
    except (lzma.LZMAError, zlib.error, EOFError, ValueError, OverflowError, MemoryError) as e:
        raise ConversionError("The compressed file is damaged.") from e


def _date(path: Path, item: _Item) -> None:
    moment = item.moment / 10_000_000 - _EPOCH
    if item.moment and moment > 0:
        os.utime(path, (moment, moment))


def _extract(source: Path, folder: Path) -> None:
    with source.open("rb") as file:
        start, packs, folders, items = _open(file)
        total, done = sum(size for f in folders for size, _ in f.parts) or 1, 0
        waiting = iter([i for i in items if i.has_data])
        for item in items:
            path = _inside(folder, item.name)
            if not item.has_data:
                if item.is_file:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.touch()
                    _date(path, item)
                else:
                    path.mkdir(parents=True, exist_ok=True)
        pack = 0
        for f in folders:
            size = packs[pack] if pack < len(packs) else 0
            content = _Content(file, start, size, f)
            start += sum(packs[pack:pack + len(f.packed)])
            pack += len(f.packed)
            for length, crc in f.parts:
                item = next(waiting, None)
                if item is None:
                    raise ConversionError("The compressed file is damaged.")
                path = _inside(folder, item.name)
                linked = item.attributes & 0x8000 and item.attributes >> 28 == 10
                path.parent.mkdir(parents=True, exist_ok=True)
                with open(os.devnull if linked else path, "wb") as out:
                    for piece in content.read(length, crc):
                        current_task().verify()
                        out.write(piece)
                        done += len(piece)
                        current_task().progress(min(0.99, done / total))
                if not linked:
                    _date(path, item)


def _number(value: int) -> bytes:
    for extra in range(8):
        if value < 1 << 7 * (extra + 1):
            first = (0xFF00 >> extra) & 0xFF | value >> 8 * extra
            return bytes([first]) + (value & (1 << 8 * extra) - 1).to_bytes(extra, "little")
    return b"\xff" + value.to_bytes(8, "little")


def _bits(values: list[bool]) -> bytes:
    data = bytearray((len(values) + 7) // 8)
    for i, value in enumerate(values):
        if value:
            data[i // 8] |= 0x80 >> i % 8
    return bytes(data)


def create(files: list[tuple[Path, str]], target: Path) -> None:
    total, done, packed = sum(path.stat().st_size for path, _ in files) or 1, 0, 0
    encoder = lzma.LZMACompressor(lzma.FORMAT_RAW, filters=[{"id": lzma.FILTER_LZMA2, "preset": 6}])
    sizes: list[int] = []
    moments: list[int] = []
    sums: list[int] = []
    with target.open("wb") as out:
        out.write(bytes(32))
        for path, _ in files:
            size = crc = 0
            with path.open("rb") as file:
                moments.append(max(0, round((os.fstat(file.fileno()).st_mtime + _EPOCH) * 10_000_000)))
                while piece := file.read(_CHUNK):
                    current_task().verify()
                    crc = zlib.crc32(piece, crc)
                    size += len(piece)
                    packed += out.write(encoder.compress(piece))
                    done += len(piece)
                    current_task().progress(min(0.99, done / total))
            sizes.append(size)
            if size:
                sums.append(crc)
        whole = [size for size in sizes if size]
        header = b"\1"
        if whole:
            packed += out.write(encoder.flush())
            header += b"\4\6\0\1\x09" + _number(packed) + b"\0"
            header += b"\7\x0b\1\0\1\x21\x21\1\x16\x0c" + _number(sum(whole)) + b"\0"
            header += b"\x08\x0d" + _number(len(whole)) + (b"\x09" + b"".join(map(_number, whole[:-1])) if len(whole) > 1 else b"")
            header += b"\x0a\1" + b"".join(struct.pack("<I", crc) for crc in sums) + b"\0\0"
        header += b"\5" + _number(len(files))
        empties = [not size for size in sizes]
        parts = [(17, b"\0" + b"".join(name.encode("utf-16-le") + b"\0\0" for _, name in files)),
                 (20, b"\1\0" + b"".join(struct.pack("<Q", moment) for moment in moments))]
        if any(empties):
            parts = [(14, _bits(empties)), (15, _bits([True] * sum(empties)))] + parts
        header += b"".join(bytes([kind]) + _number(len(data)) + data for kind, data in parts) + b"\0\0"
        out.write(header)
        place = struct.pack("<QQI", packed, len(header), zlib.crc32(header))
        out.seek(0)
        out.write(_MARK + b"\0\4" + struct.pack("<I", zlib.crc32(place)) + place)
