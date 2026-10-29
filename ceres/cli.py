"""Thin CLI: `ceres run --config run.yaml [--dry-run] [--generations FILE]`, `ceres build-images`."""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from .config import ConfigError, load


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="ceres")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run a benchmark described by a YAML config")
    r.add_argument("--config", required=True)
    r.add_argument("--dry-run", action="store_true", help="validate and print the execution matrix only")
    r.add_argument("--generations", metavar="PATH",
                   help="evaluate generations from this JSONL file instead of calling the endpoints "
                        "(format: <run_id>.generations.jsonl written by every run)")
    bi = sub.add_parser("build-images", help="build the per-language container images from ./docker")
    bi.add_argument("languages", nargs="*")
    ra = sub.add_parser("reaggregate", help="recompute summary/per_task from a prior run's solutions.jsonl")
    ra.add_argument("--config", required=True)
    ra.add_argument("--solutions", metavar="PATH",
                    help="path to <run_id>.solutions.jsonl (default: results/<run_id>.solutions.jsonl)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")

    from .orchestrator import Orchestrator, build_images, dry_run_matrix

    if args.cmd == "build-images":
        build_images(Path.cwd(), args.languages or None)
        return 0
    try:
        cfg = load(args.config)
        if args.cmd == "reaggregate":
            path = Path(args.solutions) if args.solutions else None
            Orchestrator(cfg).reaggregate(path)
            print(f"results reaggregated to {Path(cfg.results_dir) / (cfg.run_id + '.summary.json')}")
            return 0
        if args.generations and not Path(args.generations).is_file():
            raise ConfigError([f"generations file not found: {args.generations}"])
        if args.dry_run:
            rows = dry_run_matrix(cfg)
            print(f"run_id={cfg.run_id} normalization={cfg.normalization} cells={len(rows)}")
            for x in rows:
                print("  {endpoint} ({type}/{mode}) x {benchmark} x {language}: {samples_per_task} samples/task, "
                      "{repeats} repeats, image={image}".format(**x))
            return 0
        Orchestrator(cfg, Path(args.generations) if args.generations else None).run()
        print(f"results written to {Path(cfg.results_dir) / (cfg.run_id + '.summary.json')}")
        return 0
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except Exception as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
