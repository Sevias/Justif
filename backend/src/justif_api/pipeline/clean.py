"""Archive copy of a photo: cropped to the document, straightened, background cleaned.

The original stays untouched; this produces a second, "scanned-looking" image.
Two cues are combined, because receipts are often white paper on a white sheet:
- the paper outline, when it is clear (fixes perspective);
- where the OCR found the document's text (crop and skew), which works even when
  the paper edge is invisible.
Every step is one transform (a 3x3 matrix), so the OCR boxes are mapped onto the
cleaned image and the review screen can still highlight fields on it.
"""

from dataclasses import dataclass

import cv2
import numpy as np
from numpy.typing import NDArray
from PIL import Image

from justif_api.pipeline.ocr import OcrLine

Matrix = NDArray[np.float64]
Box = tuple[float, float, float, float]

MAX_SIDE = 3500  # archive resolution cap (long side, pixels)


@dataclass
class Cleaned:
    image: Image.Image
    transform: Matrix  # original pixel coords -> cleaned pixel coords
    method: str  # "paper" (outline found), "text" (cropped to text), "manual", "none"
    angle: float  # deskew applied, degrees

    def map_box(self, box: Box, src_size: tuple[int, int]) -> Box | None:
        """Map a normalized box from the original image onto the cleaned image."""
        return map_box(self.transform, box, src_size, self.image.size)


def map_box(
    transform: Matrix, box: Box, src_size: tuple[int, int], out_size: tuple[int, int]
) -> Box | None:
    """A normalized box on the original photo, through `transform`, normalized on the
    output; None when it falls outside (cropped away)."""
    sw, sh = src_size
    x0, y0, x1, y1 = box
    pts = np.array(
        [[[x0 * sw, y0 * sh], [x1 * sw, y0 * sh], [x1 * sw, y1 * sh], [x0 * sw, y1 * sh]]]
    )
    out = cv2.perspectiveTransform(pts.astype(np.float64), transform)[0]
    w, h = out_size
    nx0, ny0 = out[:, 0].min() / w, out[:, 1].min() / h
    nx1, ny1 = out[:, 0].max() / w, out[:, 1].max() / h
    if nx1 <= 0 or ny1 <= 0 or nx0 >= 1 or ny0 >= 1:
        return None
    return (max(nx0, 0.0), max(ny0, 0.0), min(nx1, 1.0), min(ny1, 1.0))


# --------------------------------------------------------------- text cluster


def _clusters(lines: list[OcrLine], gap: float) -> list[list[OcrLine]]:
    parent = list(range(len(lines)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(lines):
        for j in range(i + 1, len(lines)):
            b = lines[j]
            if (
                a.box[0] - gap <= b.box[2]
                and b.box[0] - gap <= a.box[2]
                and a.box[1] - gap <= b.box[3]
                and b.box[1] - gap <= a.box[3]
            ):
                parent[find(i)] = find(j)
    groups: dict[int, list[OcrLine]] = {}
    for i, ln in enumerate(lines):
        groups.setdefault(find(i), []).append(ln)
    return list(groups.values())


def _bbox(lines: list[OcrLine]) -> Box:
    return (
        min(ln.box[0] for ln in lines),
        min(ln.box[1] for ln in lines),
        max(ln.box[2] for ln in lines),
        max(ln.box[3] for ln in lines),
    )


def main_text_cluster(lines: list[OcrLine]) -> list[OcrLine]:
    """Lines of the main document.

    Everything the OCR read is kept, except text that is clearly elsewhere: blocks cut
    by the left or right edge that hold little text (a neighbouring page, the binder) and
    text printed sideways. Being too generous only costs a looser crop; cutting the
    document would lose information.
    """
    upright = [
        ln for ln in lines if abs(ln.angle) < 30 and ln.box[3] - ln.box[1] < ln.box[2] - ln.box[0]
    ]
    if not upright:
        return []
    heights = sorted(ln.height for ln in upright)
    groups = _clusters(upright, 2.5 * heights[len(heights) // 2])
    chars = sum(len(ln.text) for ln in upright)
    edge = 0.01
    kept: list[OcrLine] = []
    for g in groups:
        x0, _, x1, _ = _bbox(g)
        # Neighbouring pages show up on the sides; a footer cut at the bottom is ours.
        at_edge = x0 < edge or x1 > 1 - edge
        share = sum(len(ln.text) for ln in g) / chars
        if at_edge and share < 0.15:
            continue
        kept += g
    return kept or upright


def skew_angle(lines: list[OcrLine]) -> float:
    """Median baseline slope of the longer lines, in degrees."""
    angles = sorted(ln.angle for ln in lines if ln.box[2] - ln.box[0] > 0.08 and abs(ln.angle) < 20)
    if len(angles) < 3:
        return 0.0
    return angles[len(angles) // 2]


# -------------------------------------------------------------- paper outline


def _order(pts: NDArray[np.float32]) -> NDArray[np.float32]:
    s, d = pts.sum(axis=1), np.diff(pts, axis=1)[:, 0]
    return np.array(
        [pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]], np.float32
    )


def find_paper(rgb: NDArray[np.uint8], text_pts: NDArray[np.float32]) -> NDArray[np.float32] | None:
    """Quadrilateral of the sheet (pixel coords), if one clearly holds the text."""
    h, w = rgb.shape[:2]
    scale = 1000 / max(h, w)
    small = cv2.resize(rgb, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
    gray = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_RGB2GRAY), (5, 5), 0)
    hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)
    masks = []
    edges = cv2.Canny(gray, 40, 120)
    masks.append(cv2.dilate(edges, np.ones((5, 5), np.uint8)))
    # Paper: bright and unsaturated.
    paperness = cv2.subtract(hsv[:, :, 2], hsv[:, :, 1])
    _, paper = cv2.threshold(paperness, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    masks.append(cv2.morphologyEx(paper, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8)))

    area_img = small.shape[0] * small.shape[1]
    pts_small = text_pts * scale
    best: tuple[float, NDArray[np.float32]] | None = None
    for mask in masks:
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for c in sorted(contours, key=cv2.contourArea, reverse=True)[:5]:
            hull = cv2.convexHull(c)
            area = cv2.contourArea(hull)
            if not 0.2 * area_img < area < 0.97 * area_img:
                continue
            approx = cv2.approxPolyDP(hull, 0.02 * cv2.arcLength(hull, True), True)
            if len(approx) != 4:
                continue
            quad = approx.reshape(4, 2).astype(np.float32)
            if cv2.contourArea(quad) < 0.9 * area:
                continue
            inside = sum(
                cv2.pointPolygonTest(quad, (float(x), float(y)), False) >= 0 for x, y in pts_small
            )
            if len(pts_small) and inside / len(pts_small) < 0.95:
                continue
            # Prefer the tightest sheet that holds the text.
            score = -area
            if best is None or score > best[0]:
                best = (score, quad)
    if best is None:
        return None
    return _order(best[1] / scale)


# ------------------------------------------------------------------ transform


def _box_corners(lines: list[OcrLine], w: int, h: int) -> NDArray[np.float32]:
    pts = []
    for ln in lines:
        x0, y0, x1, y1 = ln.box
        pts += [(x0 * w, y0 * h), (x1 * w, y0 * h), (x1 * w, y1 * h), (x0 * w, y1 * h)]
    return np.array(pts, np.float32).reshape(-1, 2)


def _apply(m: Matrix, pts: NDArray[np.float32]) -> NDArray[np.float32]:
    if len(pts) == 0:
        return pts
    return (
        cv2.perspectiveTransform(pts.reshape(-1, 1, 2).astype(np.float64), m)
        .reshape(-1, 2)
        .astype(np.float32)
    )


def plan_transform(
    rgb: NDArray[np.uint8], lines: list[OcrLine]
) -> tuple[Matrix, tuple[int, int], str, float]:
    h, w = rgb.shape[:2]
    cluster = main_text_cluster(lines)
    corners = _box_corners(cluster, w, h)
    centers = np.array(
        [((ln.box[0] + ln.box[2]) / 2 * w, (ln.box[1] + ln.box[3]) / 2 * h) for ln in cluster],
        np.float32,
    )

    m: Matrix = np.eye(3)
    size = (w, h)
    method, angle = "none", 0.0
    quad = find_paper(rgb, centers) if len(cluster) >= 3 else None
    if quad is not None:
        tl, tr, br, bl = quad
        qw = int(max(np.linalg.norm(tr - tl), np.linalg.norm(br - bl)))
        qh = int(max(np.linalg.norm(bl - tl), np.linalg.norm(br - tr)))
        dst = np.array([[0, 0], [qw - 1, 0], [qw - 1, qh - 1], [0, qh - 1]], np.float32)
        m = cv2.getPerspectiveTransform(quad, dst).astype(np.float64)
        size, method = (qw, qh), "paper"
    else:
        angle = skew_angle(cluster)
        if abs(angle) >= 0.5:
            rot = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
            cos, sin = abs(rot[0, 0]), abs(rot[0, 1])
            nw, nh = int(h * sin + w * cos), int(h * cos + w * sin)
            rot[0, 2] += nw / 2 - w / 2
            rot[1, 2] += nh / 2 - h / 2
            m = np.vstack([rot, [0, 0, 1]])
            size = (nw, nh)
        else:
            angle = 0.0

    # Crop to the text when it fills only part of the frame (receipt on a sheet, table).
    if len(cluster) >= 3:
        pts = _apply(m, corners)
        x0, y0 = pts.min(axis=0)
        x1, y1 = pts.max(axis=0)
        cw, ch = size
        if (x1 - x0) * (y1 - y0) < 0.6 * cw * ch:
            margin = (
                0.04 * max(x1 - x0, y1 - y0)
                + 2 * float(np.median([ln.height for ln in cluster])) * h
            )
            x0, y0 = max(x0 - margin, 0), max(y0 - margin, 0)
            x1, y1 = min(x1 + margin, cw), min(y1 + margin, ch)
            m = np.array([[1, 0, -x0], [0, 1, -y0], [0, 0, 1]], np.float64) @ m
            size = (int(x1 - x0), int(y1 - y0))
            if method == "none":
                method = "text"
    return m, size, method, angle


# ------------------------------------------------------------------- cleanup


def whiten(rgb: NDArray[np.uint8]) -> NDArray[np.uint8]:
    """Even out lighting: divide by the estimated paper colour, then deepen the ink."""
    h, w = rgb.shape[:2]
    scale = 800 / max(h, w)
    small = cv2.resize(
        rgb, (max(round(w * scale), 1), max(round(h * scale), 1)), interpolation=cv2.INTER_AREA
    )
    # Dilating removes the dark text and keeps the paper (and the shadows on it).
    bg = cv2.dilate(small, np.ones((9, 9), np.uint8))
    bg = cv2.medianBlur(bg, 21)
    bg = cv2.resize(bg, (w, h), interpolation=cv2.INTER_LINEAR).astype(np.float32)
    out = rgb.astype(np.float32) / np.maximum(bg, 1.0)
    out = np.clip(out, 0, 1)
    # Same curve on every channel: ink darker, colours (stamps, highlighter) kept.
    lum = out.mean(axis=2)
    black = float(np.percentile(lum, 0.5))
    out = np.clip((out - black) / max(1 - black, 1e-3), 0, 1) ** 1.4
    return (out * 255).astype(np.uint8)


def clean(image: Image.Image, lines: list[OcrLine]) -> Cleaned:
    rgb = np.asarray(image.convert("RGB"))
    m, size, method, angle = plan_transform(rgb, lines)
    return _render(rgb, m, size, method, angle)


Quad = list[tuple[float, float]]  # top-left, top-right, bottom-right, bottom-left


def clean_manual(image: Image.Image, quad: Quad) -> Cleaned:
    """Crop to four corners chosen by hand (normalized), straightening the perspective.

    The corner order sets the orientation: the first one becomes the top-left, so
    rotating by a quarter turn is the same quad with its corners shifted.
    """
    rgb = np.asarray(image.convert("RGB"))
    h, w = rgb.shape[:2]
    src = np.array([(x * w, y * h) for x, y in quad], np.float32)
    tl, tr, br, bl = src
    qw = max(int(max(np.linalg.norm(tr - tl), np.linalg.norm(br - bl))), 1)
    qh = max(int(max(np.linalg.norm(bl - tl), np.linalg.norm(br - tr))), 1)
    dst = np.array([[0, 0], [qw - 1, 0], [qw - 1, qh - 1], [0, qh - 1]], np.float32)
    m = cv2.getPerspectiveTransform(src, dst).astype(np.float64)
    return _render(rgb, m, (qw, qh), "manual", 0.0)


def crop_quad(transform: Matrix, out_size: tuple[int, int], src_size: tuple[int, int]) -> Quad:
    """The corners of a cleaned image on the original photo (normalized, clamped)."""
    w, h = out_size
    sw, sh = src_size
    corners = np.array([[[0, 0], [w, 0], [w, h], [0, h]]], np.float64)
    pts = cv2.perspectiveTransform(corners, np.linalg.inv(transform))[0]
    return [
        (round(min(max(x / sw, 0.0), 1.0), 4), round(min(max(y / sh, 0.0), 1.0), 4)) for x, y in pts
    ]


def remap_box(
    box: Box, old: Matrix, old_size: tuple[int, int], new: Cleaned, src_size: tuple[int, int]
) -> Box | None:
    """A normalized box on a previous cleaned image, moved onto a new one."""
    ow, oh = old_size
    sw, sh = src_size
    x0, y0, x1, y1 = box
    pts = np.array(
        [[[x0 * ow, y0 * oh], [x1 * ow, y0 * oh], [x1 * ow, y1 * oh], [x0 * ow, y1 * oh]]]
    )
    src = cv2.perspectiveTransform(pts.astype(np.float64), np.linalg.inv(old))[0]
    nx0, ny0 = src[:, 0].min() / sw, src[:, 1].min() / sh
    nx1, ny1 = src[:, 0].max() / sw, src[:, 1].max() / sh
    return new.map_box((nx0, ny0, nx1, ny1), src_size)


def _render(
    rgb: NDArray[np.uint8], m: Matrix, size: tuple[int, int], method: str, angle: float
) -> Cleaned:
    w, h = size
    if max(w, h) > MAX_SIDE:
        s = MAX_SIDE / max(w, h)
        m = np.diag([s, s, 1.0]) @ m
        w, h = round(w * s), round(h * s)
    warped = cv2.warpPerspective(
        rgb,
        m,
        (max(w, 1), max(h, 1)),
        flags=cv2.INTER_LINEAR if max(w, h) < max(rgb.shape) else cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(255, 255, 255),
    )
    return Cleaned(Image.fromarray(whiten(np.asarray(warped, np.uint8))), m, method, angle)
