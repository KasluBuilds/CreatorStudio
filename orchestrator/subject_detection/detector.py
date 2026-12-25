"""Faces in one picture, found by the small open model YuNet. It says where a face is and nothing about whose it is."""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

SIDE = 640                      # the model takes square pictures of this size
STRIDES = (8, 16, 32)
MIN_SCORE = 0.7
SAME_PLACE = 0.3                # two boxes that overlap this much are one face
MODEL = {"name": "YuNet 2023mar", "file": "face_detection_yunet_2023mar.onnx", "licence": "MIT",
         "source": "https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet",
         "sha256": "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"}


class Unavailable(RuntimeError):
    """The model or the program that runs it is missing. The callers then go on without this package."""


@dataclass(frozen=True)
class Detection:
    """A face as parts (0..1) of the picture's width and height; `x` and `y` are its centre."""
    x: float
    y: float
    w: float
    h: float
    score: float


def overlap(a: Detection, b: Detection) -> float:
    w = min(a.x + a.w / 2, b.x + b.w / 2) - max(a.x - a.w / 2, b.x - b.w / 2)
    h = min(a.y + a.h / 2, b.y + b.h / 2) - max(a.y - a.h / 2, b.y - b.h / 2)
    both = max(0.0, w) * max(0.0, h)
    return both / (a.w * a.h + b.w * b.h - both) if both else 0.0


def strongest(found: list[Detection]) -> list[Detection]:
    """One box per face: of boxes that overlap, the surest stays."""
    out: list[Detection] = []
    for d in sorted(found, key=lambda d: -d.score):
        if all(overlap(d, k) < SAME_PLACE for k in out):
            out.append(d)
    return out


class FaceDetector:
    def __init__(self, model_file: str | os.PathLike, *, threads: int = 2):
        path = Path(model_file)
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise Unavailable(f"the model file {path.name} cannot be read ({type(exc).__name__})") from exc
        if hashlib.sha256(data).hexdigest() != MODEL["sha256"]:
            raise Unavailable(f"{path.name} is not the known file {MODEL['file']}; get it from {MODEL['source']}")
        try:
            import numpy
            import onnxruntime
        except ImportError as exc:
            raise Unavailable(f"the Python package {exc.name} is not installed") from exc
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads, options.log_severity_level = threads, 3
        self._np = numpy
        self._session = onnxruntime.InferenceSession(data, options, providers=["CPUExecutionProvider"])

    def __call__(self, picture: bytes, width: int, height: int) -> list[Detection]:
        """`picture`: SIDE x SIDE pixels, blue-green-red, with the content of `width` x `height` pixels in the upper left corner."""
        np = self._np
        pixels = np.frombuffer(picture, np.uint8).reshape(SIDE, SIDE, 3).transpose(2, 0, 1)[None].astype(np.float32)
        got = dict(zip([o.name for o in self._session.get_outputs()], self._session.run(None, {"input": pixels})))
        found = []
        for s in STRIDES:
            sure = np.sqrt(np.clip(got[f"cls_{s}"][0, :, 0], 0, 1) * np.clip(got[f"obj_{s}"][0, :, 0], 0, 1))
            for i in np.flatnonzero(sure >= MIN_SCORE):
                row, col = divmod(int(i), SIDE // s)
                dx, dy, dw, dh = (float(v) for v in got[f"bbox_{s}"][0, i])
                x, y, w, h = (col + dx) * s, (row + dy) * s, float(np.exp(dw)) * s, float(np.exp(dh)) * s
                if x <= width and y <= height:
                    found.append(Detection(x / width, y / height, w / width, h / height, float(sure[i])))
        return strongest(found)
