"""Measure extraction against the labelled photos.

    uv run --extra pipeline python scripts/evaluate.py [--split dev|test|all] [-v]

Labels and photos live outside the repo (default ../../justif-data). OCR results are
cached in justif-data/ocr-cache so that tuning the rules does not re-run OCR.
Reading of the scores: "high" = confidence >= 0.85, the level at which the review
screen shows a field as safe. Errors in that bucket are the ones that matter most.
"""

import argparse
import json
import re
import sys
import time
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

from justif_api.pipeline.extract import Context, extract, fold
from justif_api.pipeline.images import open_image
from justif_api.pipeline.ocr import ENGINE_NAME, OcrLine, run_ocr

HIGH, MID = 0.85, 0.6


def ocr_cached(photo: Path, cache_dir: Path) -> list[OcrLine]:
    cache = cache_dir / f"{photo.name}.{ENGINE_NAME}.json"
    if cache.exists():
        return [OcrLine.from_json(d) for d in json.loads(cache.read_text())]
    lines = run_ocr(open_image(photo.read_bytes()))
    cache.write_text(json.dumps([ln.to_json() for ln in lines]))
    return lines


def norm(s: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", fold(s or ""))


def same(field: str, pred: str | None, gold: object) -> bool:
    if gold is None:
        return pred is None
    if pred is None:
        return False
    if field == "total":
        return Decimal(pred) == Decimal(str(gold))
    if field == "supplier_name":
        a, b = norm(pred), norm(str(gold))
        return bool(a) and (a in b or b in a)
    return norm(pred) == norm(str(gold))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(Path(__file__).resolve().parents[3] / "justif-data"))
    ap.add_argument("--split", default="dev", choices=["dev", "test", "all"])
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    data = Path(args.data)
    cache_dir = data / "ocr-cache"
    cache_dir.mkdir(exist_ok=True)
    labels = [json.loads(line) for line in (data / "labels" / "labels.jsonl").open()]
    labels = [lb for lb in labels if args.split == "all" or lb["split"] == args.split]

    ctx = Context(
        own_vat_numbers=frozenset({"LU30586460"}),
        own_names=("LALULU", "Lalulu SARL-S"),
        today=date(2026, 12, 8),
    )
    fields = ["total", "date", "supplier_vat", "supplier_name", "doc_number", "doc_type",
              "category", "payment_method"]  # fmt: skip
    stats: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    vat_ok = vat_n = 0
    errors: list[str] = []
    t0 = time.time()
    for lb in labels:
        lines = ocr_cached(data / "raw" / lb["file"], cache_dir)
        ex = extract(lines, ctx)
        for f in fields:
            if f in lb.get("uncertain_fields", []):
                continue
            gold = lb.get("supplier" if f == "supplier_name" else f)
            if f == "payment_method" and gold == "personal_account":
                continue
            if f == "supplier_name" and gold is None:
                continue
            fld = ex.fields[f]
            ok = same(f, fld.value, gold)
            if gold is None and fld.value is not None and fld.confidence < MID:
                ok = True  # flagged as doubtful: the user is asked, nothing is invented
            bucket = "high" if fld.confidence >= HIGH else "mid" if fld.confidence >= MID else "low"
            stats[f][bucket][0] += ok
            stats[f][bucket][1] += 1
            if not ok:
                pred = f"pred={fld.value!s:28} conf={fld.confidence:.2f}"
                errors.append(f"#{lb['id']} {f:15} {pred}  gold={gold}")
        gold_lines = {(Decimal(str(v["rate"])), Decimal(str(v["base"])), Decimal(str(v["vat"])))
                      for v in lb["vat_lines"] if v["base"] is not None}  # fmt: skip
        pred_lines = {(v.rate, v.base, v.vat) for v in ex.vat_lines if v.base is not None}
        pred_lines = {(Decimal(str(float(r))), b, v) for r, b, v in pred_lines}
        gold_lines = {(Decimal(str(float(r))), b, v) for r, b, v in gold_lines}
        vat_n += 1
        if gold_lines == pred_lines or (not gold_lines and not pred_lines):
            vat_ok += 1
        else:
            errors.append(
                f"#{lb['id']} vat_lines       pred={sorted(pred_lines)}  gold={sorted(gold_lines)}"
            )

    print(f"{len(labels)} documents ({args.split}), {time.time() - t0:.1f}s\n")
    print(f"{'field':15} {'accuracy':>9}   {'high ≥0.85':>14} {'mid':>12} {'low <0.6':>12}")
    for f in fields:
        s = stats[f]
        tot_ok = sum(v[0] for v in s.values())
        tot = sum(v[1] for v in s.values())
        cells = []
        for b in ("high", "mid", "low"):
            ok, n = s[b]
            cells.append(f"{ok}/{n}" + (f" ({100 * ok // n}%)" if n else ""))
        acc = 100 * tot_ok / max(tot, 1)
        print(f"{f:15} {acc:8.0f}%   {cells[0]:>14} {cells[1]:>12} {cells[2]:>12}")
    print(f"{'vat_lines':15} {100 * vat_ok / max(vat_n, 1):8.0f}%   (exact set of rate/base/VAT)")
    if args.verbose:
        print("\n" + "\n".join(errors))


if __name__ == "__main__":
    sys.exit(main())
