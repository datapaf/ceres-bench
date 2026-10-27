"""In-container execution harness (stdlib only). Mounted read-only at /opt/ceres.

Builds once, then runs the program `repeats` times (once per stdin test, or once when the
benchmark has no stdin tests). Every run happens in a freshly forked process so that
RUSAGE_CHILDREN reports the peak RSS of *that run's whole process tree*; the harness'
own memory is never included, so no baseline needs subtracting.
"""
import hashlib
import json
import os
import resource
import shutil
import signal
import subprocess
import sys
import time

spec = json.load(open(sys.argv[1]))
WORK = os.environ.get("CERES_SCRATCH", "/scratch") + "/prog"
SRC = os.environ.get("CERES_WORKDIR", "/work")
TIMEOUT = spec["timeout"]
LIMIT = spec["output_limit"]


def run_once(cmd, stdin_text):
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(r)
        res = {"exit": 127, "timed_out": False, "wall_ms": 0.0, "cpu_user_ms": 0.0, "cpu_sys_ms": 0.0,
               "peak_rss_mb": 0.0, "stdout": b"", "stderr": b""}
        try:
            t0 = time.perf_counter()
            p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                 start_new_session=True, cwd=WORK)
            try:
                out, err = p.communicate((stdin_text or "").encode(), timeout=TIMEOUT)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                out, err = p.communicate()
                res["timed_out"] = True
            res["wall_ms"] = (time.perf_counter() - t0) * 1000
            ru = resource.getrusage(resource.RUSAGE_CHILDREN)
            res.update(exit=p.returncode, cpu_user_ms=ru.ru_utime * 1000, cpu_sys_ms=ru.ru_stime * 1000,
                       peak_rss_mb=ru.ru_maxrss / 1024.0, stdout=out[:LIMIT], stderr=err[-2048:])
        except Exception as e:  # noqa: BLE001
            res["stderr"] = repr(e).encode()
        payload = json.dumps({**res, "stdout": res["stdout"].decode("utf-8", "replace"),
                              "stderr": res["stderr"].decode("utf-8", "replace")}).encode()
        with os.fdopen(w, "wb") as f:
            f.write(payload)
        os._exit(0)
    os.close(w)
    chunks = []
    while True:
        b = os.read(r, 65536)
        if not b:
            break
        chunks.append(b)
    os.waitpid(pid, 0)
    raw = b"".join(chunks)
    if not raw:
        return {"exit": -1, "timed_out": False, "wall_ms": 0.0, "cpu_user_ms": 0.0, "cpu_sys_ms": 0.0,
                "peak_rss_mb": 0.0, "stdout": "", "stderr": "child produced no result"}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"exit": -1, "timed_out": False, "wall_ms": 0.0, "cpu_user_ms": 0.0, "cpu_sys_ms": 0.0,
                "peak_rss_mb": 0.0, "stdout": "", "stderr": "child produced invalid result"}


def one_repeat():
    tests = spec.get("tests")
    cases = tests if tests else [None]
    agg = {"exit": 0, "timed_out": False, "wall_ms": 0.0, "cpu_user_ms": 0.0, "cpu_sys_ms": 0.0,
           "peak_rss_mb": 0.0, "passed": True, "stderr": ""}
    h = hashlib.sha256()
    for case in cases:
        r = run_once(spec["run"], case["stdin"] if case else "")
        for k in ("wall_ms", "cpu_user_ms", "cpu_sys_ms"):
            agg[k] += r[k]
        agg["peak_rss_mb"] = max(agg["peak_rss_mb"], r["peak_rss_mb"])
        if case is not None:  # exit-code test frameworks print timings (e.g. Ruby test-unit)
            h.update(r["stdout"].encode())
        ok = r["exit"] == 0 and not r["timed_out"]
        if ok and case is not None:
            ok = r["stdout"].split() == case["expected"].split()
        elif ok and spec.get("fail_on_stderr") and r["stderr"].strip():
            ok = False
        if not ok:
            agg.update(passed=False, exit=r["exit"], timed_out=r["timed_out"], stderr=r["stderr"][-1500:])
            break
    agg["out_hash"] = h.hexdigest()[:16]
    return agg


def main():
    shutil.rmtree(WORK, ignore_errors=True)
    shutil.copytree(SRC, WORK)
    result = {"build": {"ok": True, "exit": 0, "stderr": "", "wall_ms": 0.0}, "runs": []}
    if spec.get("build"):
        t0 = time.perf_counter()
        try:
            p = subprocess.run(spec["build"], cwd=WORK, capture_output=True, text=True, timeout=spec.get("build_timeout", 120))
            result["build"] = {"ok": p.returncode == 0, "exit": p.returncode, "stderr": p.stderr[-2048:],
                               "wall_ms": (time.perf_counter() - t0) * 1000}
        except subprocess.TimeoutExpired:
            result["build"] = {"ok": False, "exit": -9, "stderr": "build timeout", "wall_ms": (time.perf_counter() - t0) * 1000}
        if not result["build"]["ok"]:
            print(json.dumps(result))
            return
    for _ in range(spec["repeats"]):
        run = one_repeat()
        result["runs"].append(run)
        if run["timed_out"]:
            break
    print(json.dumps(result))


main()
