#!/usr/bin/env bash
# Run ceres-bench on one or more config files, from the repository root.
# Optional: CERES_VLLM_REQUEST=/path/to/vllm-helper (commands: stop, serve ...)
#           CERES_LOGDIR=directory for per-run logs
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
LOGDIR="${CERES_LOGDIR:-$ROOT/results/model-mode-logs}"
mkdir -p "$LOGDIR"

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 config.yaml [config.yaml ...]" >&2
  echo "Optional: CERES_VLLM_REQUEST=helper.sh  CERES_LOGDIR=dir" >&2
  exit 1
fi

stop_alt() {
  if [[ -n "${CERES_VLLM_REQUEST:-}" ]]; then
    "$CERES_VLLM_REQUEST" stop || true
  fi
}

for cfg in "$@"; do
  name="$(basename "$cfg" .yaml)"
  echo "=== ceres run $name ==="
  (cd "$ROOT" && ceres run --config "$cfg") 2>&1 | tee "$LOGDIR/${name}.log"
done

stop_alt
echo "All model-mode evaluations finished."
