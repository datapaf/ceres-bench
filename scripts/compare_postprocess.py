"""Old vs new chat post-processing on a run's cached generations, executed in the real containers.

"old" is the assemble() the benchmark had before the post-processing rework (first fence, exact
prefix echo, last-line header echo, all MultiPL-E stop tokens). Generation cache keys follow the
layout the run was produced with: [endpoint, model, benchmark, language, task, sample, dec_hash].
usage: python scripts/compare_postprocess.py CONFIG.yaml LANG [BENCH...]
"""
import collections
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ceres import config, registry
from ceres.runner.container import ContainerRunner
from ceres.util import Cache, stable_hash


def old_assemble(lang, task, raw):
    m = re.search(r"```[^\n`]*\n(.*?)(?:```|\Z)", raw, re.S)
    code = (m.group(1) if m else ("" if re.fullmatch(r"\s*```[^\n`]*\s*", raw) else raw)) if "```" in raw else raw
    pre = task.prefix.strip()
    if pre and code.lstrip().startswith(pre):
        code = code.lstrip()[len(pre):]
    lines = task.prefix.rstrip("\n").splitlines()
    header = lines[-1].strip() if lines else ""
    stripped = code.lstrip("\n").lstrip()
    if header and stripped.startswith(header):
        rest = stripped[len(header):]
        code = rest.lstrip("\n") if rest[:1] in ("\n", "\r") else rest
    code = lang.truncate(code, list(dict.fromkeys(task.stop_tokens + lang.default_stop_tokens)))
    if not code.strip() or code.lstrip().startswith("```"):
        return None
    return task.prefix + code + task.suffix


def main(cfg_path, l, benches):
    cfg = config.load(cfg_path)
    ep = cfg.endpoints[0]
    cache = Cache(Path(cfg.results_dir) / cfg.run_id / "cache")
    dh = stable_hash([cfg.decoding, ep.mode, ep.extra_body])
    lang = registry.languages.get(l)()
    runner = ContainerRunner(cfg.execution)
    work = []
    for b in benches:
        for t in registry.benchmarks.get(b)().load(l, None, cfg.max_tasks)[0]:
            for i in range(cfg.samples_per_task):
                h = cache.get("generations", stable_hash([ep.id, ep.model, b, l, t.task_id, i, dh]))
                if h:
                    work.append((t, h["text"]))

    def verdict(program):
        if program is None:
            return "empty"
        res = runner.execute(lang, program, None)
        if not res["build"]["ok"]:
            return "build"
        return "pass" if res["runs"] and res["runs"][0]["passed"] else "fail"

    def one(arg):
        t, raw = arg
        new = lang.assemble(t, raw, ep.mode)
        return t.task_id, verdict(old_assemble(lang, t, raw)), verdict(new["program"])

    with ThreadPoolExecutor(cfg.execution.concurrency) as ex:
        res = list(ex.map(one, work))
    old_c = collections.Counter(o for _, o, _ in res)
    new_c = collections.Counter(n for _, _, n in res)
    print(f"{l} {benches}: {len(res)} generations")
    print(f"  old: {dict(old_c)}  pass@1={old_c['pass'] / len(res):.3f}")
    print(f"  new: {dict(new_c)}  pass@1={new_c['pass'] / len(res):.3f}")
    print("  changed:", dict(collections.Counter(f"{o}->{n}" for _, o, n in res if o != n)))
    for tid, o, n in res:
        if o == "pass" and n != "pass":
            print("  REGRESSION", tid, o, "->", n)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3:] or ["humaneval", "mbpp"])
