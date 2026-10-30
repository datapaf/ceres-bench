"""Container runner (R12). The host only orchestrates; generated code never runs on the host."""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

LANG_ASSETS = (Path(__file__).parent.parent / "languages" / "assets").resolve()
HARNESS_ASSETS = (Path(__file__).parent / "assets").resolve()


class ContainerError(RuntimeError):
    pass


class ContainerRunner:
    def __init__(self, exec_cfg):
        self.cfg = exec_cfg
        self._digests: dict[str, str] = {}

    # ------------------------------------------------------------ images
    def image_for(self, lang) -> str:
        return self.cfg.images.get(lang.id, lang.image)

    def digest(self, image: str) -> str:
        if image not in self._digests:
            d = None
            for fmt in ("{{index .RepoDigests 0}}", "{{.Id}}"):
                p = subprocess.run([self.cfg.runtime, "image", "inspect", "--format", fmt, image],
                                   capture_output=True, text=True)
                if p.returncode == 0 and p.stdout.strip() and "no value" not in p.stdout:
                    d = p.stdout.strip()
                    break
            if d is None:
                raise ContainerError(f"image '{image}' not found; build it with `ceres build-images`")
            self._digests[image] = d
        return self._digests[image]

    def tool_versions(self, lang) -> str:
        p = self._docker(self.image_for(lang), None, lang.toolchain_cmd, 60)
        txt = (p[1] or p[2]).strip().splitlines()
        return txt[0] if txt else "unknown"

    # ------------------------------------------------------------ low level
    def _docker(self, image, workdir: Path | None, argv: list[str], wall_timeout: float, cpuset: str | None = None):
        name = f"ceres-{uuid.uuid4().hex[:12]}"
        c = self.cfg
        cmd = [c.runtime, "run", "--rm", "--name", name,
               "--network", "none", "--read-only",
               "--tmpfs", "/scratch:rw,exec,nosuid,size=512m,mode=1777",
               "--user", "65534:65534", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
               "--pids-limit", str(c.pids), "--memory", f"{c.memory_mb}m", "--memory-swap", f"{c.memory_mb}m",
               "--cpus", str(c.cpus), "-e", "HOME=/scratch", "-e", "TMPDIR=/scratch", "-w", "/scratch",
               "-v", f"{LANG_ASSETS}:/opt/ceres:ro", "-v", f"{HARNESS_ASSETS}:/opt/ceres-harness:ro"]
        if cpuset:
            cmd += ["--cpuset-cpus", cpuset]
        if workdir is not None:
            cmd += ["-v", f"{workdir}:/work:ro"]
        cmd += [image, *argv]
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, timeout=wall_timeout)
            return p.returncode, p.stdout, p.stderr[-4096:]
        except subprocess.TimeoutExpired:
            subprocess.run([c.runtime, "rm", "-f", name], capture_output=True)
            return 124, "", "container wall-clock timeout"

    def _stage(self, td: str, files: dict[str, str], copies: dict[str, str] | None = None) -> Path:
        """files: name -> text; copies: name -> host path (large task data, not held in memory)."""
        d = Path(td)
        d.chmod(0o755)
        for n, t in files.items():
            (d / n).write_text(t, encoding="utf-8")
            (d / n).chmod(0o644)
        for n, src in (copies or {}).items():
            shutil.copyfile(src, d / n)
            (d / n).chmod(0o644)
        return d

    # ------------------------------------------------------------ operations
    def execute(self, lang, program: str, tests: list[dict] | None, repeats: int = 1, cpuset: str | None = None,
                files: dict[str, str] | None = None, copies: dict[str, str] | None = None) -> dict:
        plan = lang.plan(program)
        c = self.cfg
        spec = {"build": plan.build, "run": plan.run, "fail_on_stderr": plan.fail_on_stderr,
                "tests": tests, "repeats": repeats, "timeout": c.timeout_s,
                "output_limit": c.output_limit_kb * 1024, "build_timeout": 120}
        wall = 120 + (len(tests) if tests else 1) * c.timeout_s * repeats + 30
        with tempfile.TemporaryDirectory(prefix="ceres-") as td:
            d = self._stage(td, {**(files or {}), plan.filename: program, "spec.json": json.dumps(spec)}, copies)
            rc, out, err = self._docker(self.image_for(lang), d, ["python3", "/opt/ceres-harness/harness.py", "/work/spec.json"],
                                        wall, cpuset)
        try:
            return json.loads(out)
        except json.JSONDecodeError:
            return {"build": {"ok": False, "exit": rc, "stderr": f"container failure: {err[-500:]}", "wall_ms": 0.0},
                    "runs": [], "harness_error": True}

    def analyze(self, lang, source: str) -> dict:
        plan = lang.plan(source)
        spec = {"file": f"/scratch/prog/{plan.filename}", "dir": "/scratch/prog"}
        script = (f"mkdir -p /scratch/prog && cp /work/* /scratch/prog/ && cd /scratch/prog "
                  f"&& python3 /opt/ceres/{lang.analyzer_script} /scratch/prog/spec.json")
        with tempfile.TemporaryDirectory(prefix="ceres-") as td:
            d = self._stage(td, {plan.filename: source, "spec.json": json.dumps(spec)})
            rc, out, err = self._docker(self.image_for(lang), d, ["sh", "-c", script], 300)
        try:
            return json.loads(out.strip().splitlines()[-1])
        except (json.JSONDecodeError, IndexError):
            return {"error": f"analyzer failed (rc={rc}): {err[-300:]}", "functions": None, "forms": None, "lint": None,
                    "versions": {}}
