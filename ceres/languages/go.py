import re

from ..registry import languages
from . import postprocess as pp
from .base import Language, Plan

_IMPORT_SPEC = re.compile(r'(?:([\w.]+)\s+)?"([^"]+)"')


@languages.register("go")
class Go(Language):
    id, display, ext = "go", "Go", ".go"
    image = "ceres-go:latest"
    toolchain_cmd = ["go", "version"]
    analyzer_script = "analyze_go.py"
    balance_style = "go"
    fence_tags = ("go", "golang")

    def plan(self, program):
        # MultiPL-E ships `package <name>_test` + testing.T; LiveCodeBench uses package main.
        pkg = re.search(r"(?m)^package\s+(\w+)", program)
        name = pkg.group(1) if pkg else "main"
        if name.endswith("_test"):
            return Plan(
                "solution_test.go",
                ["sh", "-c", "go mod init ceres >/dev/null 2>&1 || true; go test -c -o prog"],
                ["./prog", "-test.count=1", "-test.parallel=1"],
            )
        return Plan(
            "main.go",
            ["sh", "-c", "go mod init ceres >/dev/null 2>&1 || true; go build -o prog ."],
            ["./prog"],
        )

    def startup_program(self, program):
        pkg = re.search(r"(?m)^package\s+(\w+)", program)
        if pkg and pkg.group(1).endswith("_test"):
            return f'package {pkg.group(1)}\n\nimport "testing"\n\nfunc TestStartup(t *testing.T) {{}}\n'
        return "package main\n\nfunc main() {}\n"

    def locate(self, code, header):
        return pp.locate_brace(code, header, "go")

    def items(self, text, member):
        out = []
        for src, first in pp.chunks_brace(text, "go"):
            if first.startswith("import"):
                out.append((src, "import", None))
            elif re.match(r"func\s+(?:main|(?:Test|Benchmark|Example|Fuzz)\w*)\s*\(", first) or first.startswith("package"):
                out.append((src, "drop", None))
            elif m := re.match(r"func\s+(?:\([^)]*\)\s*)?(\w+)", first):
                # methods share names across receivers; key them by receiver+name
                recv = re.match(r"func\s+\(([^)]*)\)", first)
                out.append((src, "def", f"{recv.group(1).split()[-1]}.{m.group(1)}" if recv else m.group(1)))
            elif m := re.match(r"(?:type|var|const)\s+(?:\(\s*)?(\w+)", first):
                out.append((src, "def", m.group(1)))
            else:
                out.append((src, "drop", None))
        return out

    def defined_names(self, scaffold):
        return set(re.findall(r"(?m)^(?:func|type|var|const)\s+(\w+)", scaffold))

    def inject_imports(self, prefix, imports, kept, answer):
        have = set(re.findall(r'"([^"]+)"', "\n".join(l for l in prefix.splitlines() if "import" in l or l.strip().startswith('"'))))
        specs = []
        for chunk in imports:
            for alias, path in _IMPORT_SPEC.findall(chunk):
                name = alias or path.rsplit("/", 1)[-1]
                # An import the model never uses is its own compile error and is kept; only one used
                # solely by code we drop (its main/tests) is skipped, since that error would be ours.
                ref = rf"\b{re.escape(name)}\."
                dropped_only = re.search(ref, answer) and not re.search(ref, kept)
                if path not in have and (name in ("_", ".") or not dropped_only):
                    specs.append(f'{alias + " " if alias else ""}"{path}"')
                    have.add(path)
        if not specs:
            return prefix
        block = re.search(r"(?m)^import\s*\(\s*\n", prefix)
        if block:
            i = block.end()
            return prefix[:i] + "".join(f"    {s}\n" for s in specs) + prefix[i:]
        pkg = re.search(r"(?m)^package\s+\w+[^\n]*\n", prefix)
        i = pkg.end() if pkg else 0
        return prefix[:i] + "".join(f"import {s}\n" for s in specs) + prefix[i:]
