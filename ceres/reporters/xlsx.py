"""Append-only results/metrics.xlsx laid out like the reference workbook (R15).

One row per run x model x benchmark; language blocks (Mean / Median / Std) side by side.
"""
from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font

LANGS = ["python", "java", "go", "rust", "ruby", "racket", "d"]
LABEL = {"python": "Python", "java": "Java", "go": "Go", "rust": "Rust", "ruby": "Ruby", "racket": "Racket", "d": "D"}
STAT = ["Mean", "Median", "Std"]
ID_COLS = ["Run", "Model", "Benchmark"]
SCORE_COLS = ["C", "S_E", "S_R", "S_S", "Q", "ceres_score"]


def _sheet(wb, title, sub, label=lambda l: LABEL[l]):
    if title in wb.sheetnames:
        return wb[title]
    ws = wb.create_sheet(title)
    ws.append(ID_COLS + [x for l in LANGS for x in [label(l)] + [None] * (len(sub) - 1)])
    ws.append([None] * len(ID_COLS) + sub * len(LANGS))
    for r in (1, 2):
        for c in ws[r]:
            c.font = Font(bold=True)
    return ws


def _row(ws, ident, per_lang: dict, width: int):
    vals = list(ident)
    for l in LANGS:
        vals += per_lang.get(l) or [None] * width
    ws.append(vals)


def _stats(st):
    return [st["mean"], st["median"], st["std"]] if st else [None] * 3


def append(path: Path, cfg, run_meta: dict, results: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = load_workbook(path) if path.exists() else Workbook()
    if "Sheet" in wb.sheetnames and len(wb.sheetnames) == 1 and wb["Sheet"].max_row == 1:
        del wb["Sheet"]

    kmax = max(cfg.effective_pass_k or [1])
    sp = wb["Sampling Params"] if "Sampling Params" in wb.sheetnames else wb.create_sheet("Sampling Params")
    if sp.max_row <= 1 and sp["A1"].value is None:
        sp.append(["Param", "Value"])
        for c in sp[1]:
            c.font = Font(bold=True)
    dec = cfg.decoding
    for ep_id, ep in results.items():
        for row in [("Run", cfg.run_id), ("Model", ep["endpoint"]["model"]),
                    ("Max Length Generation", dec.get("max_tokens")), ("Temperature", dec.get("temperature")),
                    ("Top P", dec.get("top_p")), ("Number of Samples", cfg.samples_per_task),
                    ("pass@k (k)", kmax), ("Repeats per Solution", cfg.repeats_per_solution),
                    ("Normalization", cfg.normalization), (None, None)]:
            sp.append(list(row))

    corr = _sheet(wb, "Correctness", ["pass@1", "pass@k"])
    wall = _sheet(wb, "Wall Time (Correct), ms", STAT)
    rss = _sheet(wb, "RSS (Correct), mb", STAT)
    cc = _sheet(wb, "CC  Depth (Correct)", STAT,
                lambda l: f"{LABEL[l]} ({'Nesting Depth' if l == 'racket' else 'Cognitive Complexity'})")
    lint = _sheet(wb, "Linter Score (Correct)", STAT)
    score = _sheet(wb, "CERES Score", SCORE_COLS)

    for ep_id, ep in results.items():
        for b, bnode in ep["benchmarks"].items():
            ident = [cfg.run_id, ep["endpoint"]["model"], b]
            pc, pw, pr, pcc, pl, ps = ({} for _ in range(6))
            for l, cell in bnode["languages"].items():
                g = cell["metric_groups"]
                c = g["correctness"]
                pc[l] = [c.get("pass@1", c.get("resolved_rate")), c.get(f"pass@{kmax}")]
                pw[l] = _stats(g["efficiency"]["wall_time_ms"]["correct"] if g["efficiency"].get("wall_time_ms") else None)
                pr[l] = _stats(g["efficiency"]["peak_rss_mb"]["correct"] if g["efficiency"].get("peak_rss_mb") else None)
                m = "max_paren_nesting_depth" if l == "racket" else "cognitive_complexity"
                pcc[l] = _stats(g["readability"][m]["correct"] if g["readability"].get(m) else None)
                pl[l] = _stats(g["style"]["linter_score"]["correct"] if g["style"].get("linter_score") else None)
                s = cell["ceres_score"]
                ps[l] = [s.get(k) for k in SCORE_COLS]
            _row(corr, ident, pc, 2)
            _row(wall, ident, pw, 3)
            _row(rss, ident, pr, 3)
            _row(cc, ident, pcc, 3)
            _row(lint, ident, pl, 3)
            _row(score, ident, ps, 6)
    wb.save(path)
