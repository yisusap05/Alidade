from __future__ import annotations

import io
import pickle
import sys
import zipfile
from pathlib import Path

import numpy as np

_KINDS = {"FloatStorage": np.float32, "HalfStorage": np.float16, "DoubleStorage": np.float64, "LongStorage": np.int64}


class _Dic(dict):
    pass


class _Reader(pickle.Unpickler):
    def __init__(self, file: zipfile.ZipFile, index: str) -> None:
        super().__init__(io.BytesIO(file.read(index)))
        self.file, self.root = file, index.rsplit("/", 1)[0]

    def find_class(self, module: str, name: str) -> object:
        if module == "collections" and name == "OrderedDict":
            return _Dic
        if module == "torch" and name in _KINDS:
            return _KINDS[name]
        if module == "torch._utils" and name in ("_rebuild_tensor_v2", "_rebuild_parameter"):
            return self._tensor if name == "_rebuild_tensor_v2" else (lambda data, *_: data)
        raise pickle.UnpicklingError(f"No permitido: {module}.{name}")

    def persistent_load(self, pid: tuple) -> np.ndarray:
        _, kind, key, _, _ = pid
        return np.frombuffer(self.file.read(f"{self.root}/data/{key}"), kind)

    @staticmethod
    def _tensor(data: np.ndarray, start: int, shape: tuple, steps: tuple, *_: object) -> np.ndarray:
        chunk = data[start:]
        return np.lib.stride_tricks.as_strided(chunk, shape, [p * data.itemsize for p in steps]).copy()


def read_pth(path: Path) -> dict[str, np.ndarray]:
    with zipfile.ZipFile(path) as file:
        index = next(n for n in file.namelist() if n.endswith("/data.pkl"))
        data = _Reader(file, index).load()
    return data.get("params_ema") or data.get("params") or data


def _var(n: int) -> bytes:
    output = bytearray()
    while n > 127:
        output.append(n & 127 | 128)
        n >>= 7
    return bytes([*output, n])


def _n(field_name: int, value: int) -> bytes:
    return _var(field_name << 3) + _var(value)


def _b(field_name: int, value: bytes | str) -> bytes:
    data = value.encode() if isinstance(value, str) else value
    return _var(field_name << 3 | 2) + _var(len(data)) + data


def _tensor(name: str, data: np.ndarray) -> bytes:
    kind = {np.dtype(np.float32): 1, np.dtype(np.int64): 7}[data.dtype]
    return b"".join(_n(1, d) for d in data.shape) + _n(2, kind) + _b(8, name) + _b(9, data.tobytes())


def _attribute(name: str, value: object) -> bytes:
    if isinstance(value, str):
        return _b(1, name) + _b(4, value) + _n(20, 3)
    if isinstance(value, int):
        return _b(1, name) + _n(3, value) + _n(20, 2)
    return _b(1, name) + b"".join(_n(8, v) for v in value) + _n(20, 7)


def _node(kind: str, entries: list[str], output: str, **attributes: object) -> bytes:
    return (b"".join(_b(1, e) for e in entries) + _b(2, output) + _b(3, output) + _b(4, kind)
            + b"".join(_b(5, _attribute(k, v)) for k, v in attributes.items()))


def _value(name: str, shape: tuple) -> bytes:
    sides = b"".join(_b(1, _b(2, d) if isinstance(d, str) else _n(1, d)) for d in shape)
    return _b(1, name) + _b(2, _b(1, _n(1, 1) + _b(2, sides)))


def to_onnx(weights: dict[str, np.ndarray], side: int) -> bytes:
    nodes, tensors, last = [], [], "x"
    indexes = sorted({int(k.split(".")[1]) for k in weights})
    for i in indexes:
        weight = weights[f"body.{i}.weight"].astype(np.float32)
        output = f"c{i}"
        if weight.ndim == 4:
            tensors += [_tensor(f"w{i}", weight), _tensor(f"b{i}", weights[f"body.{i}.bias"].astype(np.float32))]
            nodes.append(_node("Conv", [last, f"w{i}", f"b{i}"], output, kernel_shape=(3, 3), pads=(1, 1, 1, 1), strides=(1, 1)))
        else:
            tensors.append(_tensor(f"w{i}", weight.reshape(-1, 1, 1)))
            nodes.append(_node("PRelu", [last, f"w{i}"], output))
        last = output
    nodes.append(_node("DepthToSpace", [last], "large", blocksize=4, mode="CRD"))
    tensors += [_tensor("empty", np.zeros(0, np.float32)), _tensor("scales", np.array([1, 1, 4, 4], np.float32))]
    nodes.append(_node("Resize", ["x", "empty", "scales"], "base", mode="nearest", coordinate_transformation_mode="asymmetric", nearest_mode="floor"))
    nodes.append(_node("Add", ["large", "base"], "y"))
    graph = (b"".join(_b(1, n) for n in nodes) + _b(2, "upscale") + b"".join(_b(5, t) for t in tensors)
             + _b(11, _value("x", (1, 3, side, side))) + _b(12, _value("y", (1, 3, side * 4, side * 4))))
    return _n(1, 8) + _b(2, "alidade") + _b(7, graph) + _b(8, _b(1, "") + _n(2, 13))


if __name__ == "__main__":
    source, target = map(Path, sys.argv[1:3])
    target.write_bytes(to_onnx(read_pth(source), 192))
    print(target, target.stat().st_size)
