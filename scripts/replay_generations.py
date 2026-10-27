"""Replay cached chat generations of a run through assemble + the real containers.

Generations are matched to tasks by the function header they contain (the cache key layout may
differ between versions). Prints pass counts and the build/run errors of failures so that
post-processing faults can be told apart from model errors.
usage: python scripts/replay_generations.py RUN_DIR LANG [LANG...]
"""
import collections
import glob
import json
import sys
from concurrent.futures import ThreadPoolExecutor

from ceres import registry
from ceres.config import ExecCfg
from ceres.languages import postprocess as pp
from ceres.runner.container import ContainerRunner


def main(run, langs):
    runner = ContainerRunner(ExecCfg(timeout_s=20))
    gens = [json.load(open(f))["text"] for f in glob.glob(f"{run}/cache/generations/*/*.json")]
    for l in langs:
        lang = registry.languages.get(l)()
        tasks = []
        for b in ("humaneval", "mbpp"):
            tasks += registry.benchmarks.get(b)().load(l, None, None)[0]
        by_header = {pp.compact(lang._header_line(t.prefix)): t for t in tasks}
        work = []
        for g in gens:
            c = pp.compact(pp.clean_chat(g))
            hits = [t for h, t in by_header.items() if h in c]
            if hits:
                work.append((max(hits, key=lambda t: len(t.prefix)), g))

        def run_one(arg):
            t, g = arg
            a = lang.assemble(t, g, "chat")
            if a["error"]:
                return t.task_id, a["error"], ""
            res = runner.execute(lang, a["program"], None)
            if not res["build"]["ok"]:
                return t.task_id, "build", res["build"]["stderr"].strip().splitlines()[-1][:160] if res["build"]["stderr"].strip() else ""
            r = res["runs"][0]
            return t.task_id, "pass" if r["passed"] else "fail", (r["stderr"] or "").strip()[-160:]

        with ThreadPoolExecutor(8) as ex:
            results = list(ex.map(run_one, work))
        c = collections.Counter(k for _, k, _ in results)
        print(f"== {l}: {len(work)} generations matched; {dict(c)}")
        for tid, k, msg in results:
            if k == "build":
                print(f"   BUILD {tid}: {msg}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
