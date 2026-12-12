"""Evaluate an LLM on expense categories, against documents a person has validated.

Two steps, so the database is read once and the model can be tried many times:

    uv run python scripts/categorize_eval.py export gold.jsonl
    uv run python scripts/categorize_eval.py run gold.jsonl \
        --base-url http://<vm>:8000/v1 --model qwen2.5-7b-instruct [--api-key ...]

`export` keeps the validated documents that have a category: the label is what the
person confirmed, `rules` is what the keyword rules proposed. `run` sends each OCR text
to an OpenAI-compatible /chat/completions endpoint (vLLM, llama.cpp server, LM Studio,
Ollama's /v1) and reports accuracy, the confusions, and the answers that are not a
known key. Nothing is written to the database.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from collections import Counter
from pathlib import Path

from justif_api.pipeline.rules import CATEGORIES, CATEGORY_BY_KEY

MAX_CHARS = 3000  # receipts are short; this keeps a 7B model's context small and fast


def export(out: Path) -> int:
    from sqlalchemy import text

    from justif_api.db import get_engine

    sql = text(
        """
        select d.id, f.value as label, f.extracted_value as rules, p.ocr
        from document d
        join extracted_field f on f.document_id = d.id and f.name = 'category'
        join page p on p.document_id = d.id and p.index = 0
        where d.status = 'validated' and f.value is not null
        order by d.created_at
        """
    )
    rows = 0
    with get_engine().connect() as conn, out.open("w", encoding="utf-8") as fh:
        for doc_id, label, rules, ocr in conn.execute(sql):
            lines = [ln.get("text", "") for ln in ocr]
            fh.write(
                json.dumps(
                    {
                        "id": str(doc_id),
                        "label": label,
                        "rules": rules,
                        "text": "\n".join(lines)[:MAX_CHARS],
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            rows += 1
    print(f"{rows} labelled documents written to {out}")
    return rows


def prompt_for(doc_text: str) -> list[dict[str, str]]:
    keys = "\n".join(f"- {c.key} : {c.label} ({c.pcn})" for c in CATEGORIES)
    system = (
        "Tu classes un justificatif comptable (facture, ticket, note) dans une seule catégorie "
        "de dépense d'une société luxembourgeoise. Catégories possibles :\n"
        f"{keys}\n"
        "Réponds uniquement par la clé exacte de la catégorie (par ex. fuel), sans rien d'autre."
    )
    user = f'Texte OCR du justificatif :\n"""\n{doc_text}\n"""'
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def ask(base_url: str, model: str, api_key: str | None, messages: list[dict[str, str]]) -> str:
    body = json.dumps(
        {"model": model, "messages": messages, "temperature": 0, "max_tokens": 1024}
    ).encode()
    # The URL is the endpoint the person gave on the command line, on purpose.
    req = urllib.request.Request(  # noqa: S310
        base_url.rstrip("/") + "/chat/completions",
        data=body,
        headers={
            "Content-Type": "application/json",
            **({"Authorization": f"Bearer {api_key}"} if api_key else {}),
        },
    )
    with urllib.request.urlopen(req, timeout=120) as res:  # noqa: S310
        data = json.load(res)
    return data["choices"][0]["message"]["content"]


def normalise(answer: str) -> str:
    """The first word of the answer, without quotes or punctuation: 'fuel.' -> 'fuel'."""
    words = answer.strip().strip("`\"' ").split()
    return words[0].strip(".,;:`\"'").lower() if words else ""


def run(gold: Path, base_url: str, model: str, api_key: str | None, report: Path | None) -> None:
    docs = [json.loads(line) for line in gold.read_text(encoding="utf-8").splitlines() if line]
    correct_llm = correct_rules = invalid = 0
    confusions: Counter[tuple[str, str]] = Counter()
    details = []
    started = time.monotonic()
    for doc in docs:
        t0 = time.monotonic()
        try:
            answer = normalise(ask(base_url, model, api_key, prompt_for(doc["text"])))
        except Exception as exc:  # network or server error: count it, keep going
            answer = f"ERROR {exc}"
        elapsed = time.monotonic() - t0
        if answer not in CATEGORY_BY_KEY:
            invalid += 1
        ok = answer == doc["label"]
        correct_llm += ok
        correct_rules += doc["rules"] == doc["label"]
        if not ok:
            confusions[(doc["label"], answer)] += 1
        details.append(
            {
                "id": doc["id"],
                "label": doc["label"],
                "rules": doc["rules"],
                "llm": answer,
                "seconds": round(elapsed, 2),
            }
        )
        print(f"{'ok ' if ok else 'KO '} {doc['label']:<18} llm={answer:<18} rules={doc['rules']}")

    n = len(docs)
    if n == 0:
        print("no documents in the gold file")
        return
    print(
        f"\n{n} documents in {time.monotonic() - started:.0f}s\n"
        f"LLM   top-1: {correct_llm}/{n} = {correct_llm / n:.0%}"
        f"   (answers not in the list: {invalid})\n"
        f"Rules top-1: {correct_rules}/{n} = {correct_rules / n:.0%}"
    )
    if confusions:
        print("confusions (label -> llm):")
        for (label, answer), count in confusions.most_common():
            print(f"  {count} x {label} -> {answer}")
    if report:
        report.write_text(json.dumps(details, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"details written to {report}")


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    ex = sub.add_parser("export", help="write the labelled documents to a JSONL file")
    ex.add_argument("out", type=Path)
    rn = sub.add_parser("run", help="ask the model about each labelled document")
    rn.add_argument("gold", type=Path)
    rn.add_argument("--base-url", required=True, help="e.g. http://vm:8000/v1")
    rn.add_argument("--model", required=True)
    rn.add_argument("--api-key", default=None)
    rn.add_argument("--report", type=Path, default=None, help="JSON file with every answer")
    args = parser.parse_args(argv)
    if args.cmd == "export":
        export(args.out)
    else:
        run(args.gold, args.base_url, args.model, args.api_key, args.report)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
