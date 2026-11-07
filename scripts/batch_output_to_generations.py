#!/usr/bin/env python3
"""Convert an OpenAI Batch output JSONL + ceres manifest into generations.jsonl.

usage:
  python scripts/batch_output_to_generations.py \\
    results/gpt-5.4-nano-batch-manifest.jsonl \\
    batch_output.jsonl \\
    results/gpt-5.4-nano.generations.jsonl

Then:
  ceres run --config path/to/config.yaml \\
    --generations results/gpt-5.4-nano.generations.jsonl
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def text_from_body(body: dict) -> str:
    choice = (body.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    return (msg.get("content") or msg.get("reasoning_content") or msg.get("reasoning")
            or choice.get("text") or "")


def main(manifest_path: str, batch_out_path: str, generations_path: str) -> None:
    meta = {json.loads(l)["custom_id"]: json.loads(l)
            for l in Path(manifest_path).read_text().splitlines() if l.strip()}
    seen, missing, failed = set(), 0, 0
    with Path(generations_path).open("w", encoding="utf-8") as out:
        for n, line in enumerate(Path(batch_out_path).read_text().splitlines(), 1):
            if not line.strip():
                continue
            row = json.loads(line)
            cid = row.get("custom_id")
            m = meta.get(cid)
            if not m:
                print(f"warning: unknown custom_id on line {n}: {cid}", file=sys.stderr)
                continue
            seen.add(cid)
            err = row.get("error")
            resp = row.get("response") or {}
            if err or resp.get("status_code", 200) >= 400:
                failed += 1
                continue
            text = text_from_body(resp.get("body") or {})
            if not (text or "").strip():
                failed += 1
                continue
            out.write(json.dumps({
                "endpoint": m["endpoint"],
                "model": m.get("model"),
                "benchmark": m["benchmark"],
                "language": m["language"],
                "task_id": m["task_id"],
                "sample_index": m["sample_index"],
                "text": text,
            }, ensure_ascii=False) + "\n")
    missing = len(meta) - len(seen)
    print(f"wrote {generations_path}: matched={len(seen)}/{len(meta)} failed_or_empty={failed} missing_in_output={missing}")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        print(__doc__.strip(), file=sys.stderr)
        sys.exit(2)
    main(*sys.argv[1:])
