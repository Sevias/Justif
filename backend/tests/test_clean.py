import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

pytest.importorskip("cv2")
pytest.importorskip("rapidocr")

from justif_api.pipeline.clean import clean  # noqa: E402
from justif_api.pipeline.ocr import run_ocr  # noqa: E402


def receipt_on_table(angle: float) -> Image.Image:
    paper = Image.new("RGB", (700, 1000), (245, 243, 238))
    draw = ImageDraw.Draw(paper)
    font = ImageFont.load_default(size=40)
    for i, text in enumerate(
        ["CAFE DU COIN", "Espresso   2.80", "TVA 17%    0.41", "TOTAL      2.80"]
    ):
        draw.text((50, 80 + i * 120), text, fill=(30, 30, 30), font=font)
    table = Image.new("RGB", (1600, 1600), (120, 70, 30))
    # A shadow across the table and the paper.
    tilted = paper.rotate(angle, expand=True, fillcolor=(120, 70, 30))
    table.paste(tilted, (400, 250))
    shade = Image.new("L", table.size, 0)
    ImageDraw.Draw(shade).rectangle((0, 800, 1600, 1600), fill=70)
    return Image.composite(Image.new("RGB", table.size, "black"), table, shade)


def test_crops_straightens_and_whitens() -> None:
    photo = receipt_on_table(angle=6)
    lines = run_ocr(photo)
    result = clean(photo, lines)

    assert result.method in ("paper", "text")
    w, h = result.image.size
    assert w < 1000 and h < 1300  # the table is gone
    assert h > w  # still a portrait receipt
    # Paper is white again, in the shadow too.
    bottom = result.image.crop((w // 4, int(h * 0.8), 3 * w // 4, int(h * 0.9))).convert("L")
    assert np.asarray(bottom).mean() > 225

    # Text is still readable on the cleaned copy, and boxes follow the transform.
    total = next(ln for ln in lines if "TOTAL" in ln.text)
    box = result.map_box(total.box, photo.size)
    assert box is not None
    x0, y0, x1, y1 = box
    crop = result.image.crop((int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h)))
    assert "TOTAL" in " ".join(ln.text for ln in run_ocr(crop))


def test_no_text_keeps_the_photo() -> None:
    photo = Image.new("RGB", (800, 600), (200, 200, 200))
    result = clean(photo, [])
    assert result.method == "none"
    assert result.image.size == (800, 600)
