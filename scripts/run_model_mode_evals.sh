#!/usr/bin/env bash
# Run ceres-bench model-mode evaluations one model at a time.
# Never stops the vLLM server on port 8000 (Qwen3.5-2B).
set -euo pipefail

ROOT="/home/georgy/ceres-bench"
VLLM_REQ="/home/georgy/other/vllm_alt_request.sh"
LOGDIR="/home/georgy/ceres-bench/results/model-mode-logs"
mkdir -p "$LOGDIR"

stop_alt() { "$VLLM_REQ" stop || true; }

serve_alt() {
  # Usage: serve_alt <model> [extra vllm args...]
  "$VLLM_REQ" serve "$@"
}

run_ceres() {
  local cfg="$1"
  local name="$2"
  echo "=== ceres run $name ==="
  (cd "$ROOT" && ceres run --config "$cfg") 2>&1 | tee "$LOGDIR/${name}.log"
}

# 1) Remote — no local vLLM
stop_alt
run_ceres examples/eval-gpt-oss-120b-model.yaml gpt-oss-120b

# 2) Qwen 2B — already on :8000
run_ceres examples/eval-qwen35-2b-model.yaml qwen35-2b

# 3) DeepSeek 1.3B on :8001 (vllm2 tmux daemon)
stop_alt
bash "$ROOT/scripts/prepare_dsc_tokenizer.sh"
DSC_TOK="$ROOT/docker/tokenizers/deepseek-coder-1.3b-instruct"
serve_alt deepseek-ai/deepseek-coder-1.3b-instruct \
  --tokenizer "$DSC_TOK" \
  --enforce-eager \
  --max-model-len 8192 --gpu-memory-utilization 0.08 --max-num-seqs 16
run_ceres examples/eval-dsc-1.3b-model.yaml dsc-1.3b
stop_alt

# 4) Qwen 27B FP8 on :8001
serve_alt Qwen/Qwen3.5-27B-FP8 \
  --max-model-len 8192 --gpu-memory-utilization 0.75 --max-num-seqs 16
run_ceres examples/eval-qwen35-27b-model.yaml qwen35-27b
stop_alt

# 5) Gemma on :8001
serve_alt google/gemma-4-26B-A4B-it \
  --max-model-len 8192 --gpu-memory-utilization 0.75 --max-num-seqs 16
run_ceres examples/eval-gemma-26b-model.yaml gemma-26b
stop_alt

echo "All model-mode evaluations finished."
echo "t2 session staying open — attach with: tmux attach -t t2"
exec bash -l
