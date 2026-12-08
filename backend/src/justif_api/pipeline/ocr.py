import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import numpy as np
from PIL import Image

ENGINE_NAME = "rapidocr-ppocrv6"


@dataclass(frozen=True)
class OcrLine:
    text: str
    score: float
    # Bounding box normalized to the image size: x0, y0, x1, y1 in [0, 1].
    box: tuple[float, float, float, float]
    # Slope of the text baseline in degrees (positive = clockwise), for deskewing.
    angle: float = 0.0

    @property
    def cy(self) -> float:
        return (self.box[1] + self.box[3]) / 2

    @property
    def height(self) -> float:
        return self.box[3] - self.box[1]

    def to_json(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "score": round(self.score, 4),
            "box": [round(v, 5) for v in self.box],
            "angle": round(self.angle, 2),
        }

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> "OcrLine":
        x0, y0, x1, y1 = d["box"]
        return cls(d["text"], float(d["score"]), (x0, y0, x1, y1), float(d.get("angle", 0.0)))


@lru_cache(maxsize=1)
def _engine() -> Any:
    from rapidocr import RapidOCR

    return RapidOCR(params={"Global.log_level": "warning"})


def run_ocr(image: Image.Image) -> list[OcrLine]:
    result = _engine()(np.asarray(image))
    if result.boxes is None:
        return []
    w, h = image.width, image.height
    lines = []
    for pts, text, score in zip(result.boxes, result.txts, result.scores, strict=True):
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        box = (float(min(xs)) / w, float(min(ys)) / h, float(max(xs)) / w, float(max(ys)) / h)
        # Points are top-left, top-right, bottom-right, bottom-left.
        dx, dy = float(pts[1][0] - pts[0][0]), float(pts[1][1] - pts[0][1])
        angle = math.degrees(math.atan2(dy, dx)) if dx > 0 else 0.0
        lines.append(OcrLine(str(text).strip(), float(score), box, angle))
    return [ln for ln in lines if ln.text]
