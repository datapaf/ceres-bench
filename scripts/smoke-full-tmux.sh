#!/usr/bin/env bash
# Smoke-run the configs given on the command line.
# Usage: scripts/smoke-full-tmux.sh config.yaml [config.yaml ...]
set -uo pipefail

if [[ $# -lt 1 ]]; then
  echo "Usage: $0 config.yaml [config.yaml ...]" >&2
  exit 1
fi

cd "$(dirname "$0")/.."
# Hugging Face hub offline flags break dataset revision lookup even when data is cached locally.
unset HF_HUB_OFFLINE HF_DATASETS_OFFLINE TRANSFORMERS_OFFLINE
LOG=results/smoke-full-$(date -u +%Y%m%dT%H%M%SZ).log
mkdir -p results
exec > >(tee -a "$LOG") 2>&1

echo "=== CERES full smoke started $(date -u) ==="
echo "log: $LOG"

if [[ -x /tmp/v/bin/ceres ]]; then
  PY=/tmp/v/bin
elif [[ -x .venv/bin/ceres ]]; then
  PY=.venv/bin
else
  PY=""
fi
if [[ -n "$PY" ]]; then
  # shellcheck disable=SC1091
  source "$(dirname "$PY")/activate" 2>/dev/null || true
else
  python3 -m pip install -q -e '.[datasets,swebench]' --user
  export PATH="$HOME/.local/bin:$PATH"
fi

pip install -q -e '.[datasets,swebench]' 2>/dev/null || python3 -m pip install -q -e '.[datasets,swebench]'

echo "--- building language images (may take a while) ---"
ONLY="${CERES_BUILD_IMAGES:-}"
for lang in python java go rust ruby racket d; do
  if [[ -n "$ONLY" && "$ONLY" != "$lang" ]]; then
    continue
  fi
  if [[ "${CERES_SKIP_IMAGE_BUILD:-}" == 1 ]] && docker image inspect "ceres-${lang}:latest" &>/dev/null; then
    echo ">> skip build (exists): ceres-${lang}:latest"
    continue
  fi
  echo ">> docker build ceres-${lang}:latest"
  docker build -t "ceres-${lang}:latest" "docker/${lang}" || { echo "WARN: build failed for $lang"; }
done

for cfg in "$@"; do
  echo "--- dry-run: $cfg ---"
  ceres run --config "$cfg" --dry-run || exit 1
done

for cfg in "$@"; do
  echo "--- run: $cfg ---"
  if ceres run --config "$cfg"; then
    echo "$cfg: OK"
  else
    echo "$cfg: FAILED (see log)"
  fi
done

echo "=== CERES full smoke finished $(date -u) ==="
