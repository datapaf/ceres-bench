#!/usr/bin/env bash
# Full-matrix smoke: all languages × all benchmarks (valid pairs only). Fastest endpoint only.
set -uo pipefail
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

echo "--- dry-run: completion matrix ---"
ceres run --config examples/smoke-full-completion.yaml --dry-run || exit 1
echo "--- dry-run: swebench ---"
ceres run --config examples/smoke-full-swebench.yaml --dry-run || exit 1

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

echo "--- run: humaneval + mbpp + livecodebench × 6 languages ---"
if ceres run --config examples/smoke-full-completion.yaml; then
  echo "completion run: OK"
else
  echo "completion run: FAILED (see log)"
fi

echo "--- run: swebench × python/java/rust/ruby (heavy; may fail without SWE images) ---"
if ceres run --config examples/smoke-full-swebench.yaml; then
  echo "swebench run: OK"
else
  echo "swebench run: FAILED (often expected on a minimal host — generation may still be cached)"
fi

echo "=== CERES full smoke finished $(date -u) ==="
echo "Summaries: results/smoke-full-completion.summary.json results/smoke-full-swebench.summary.json"
echo "metrics.xlsx updated under results/"
echo "Shell stays open (tmux t2)."
