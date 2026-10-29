#!/usr/bin/env bash
# Fix DeepSeek Coder instruct tokenizer for vLLM/transformers 5.x (use PreTrainedTokenizerFast, not LlamaTokenizer).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/docker/tokenizers/deepseek-coder-1.3b-instruct"
SNAP="$(ls -d "$HOME/.cache/huggingface/hub/models--deepseek-ai--deepseek-coder-1.3b-instruct/snapshots"/*/ 2>/dev/null | head -1)"
[[ -n "$SNAP" && -f "$SNAP/tokenizer.json" ]] || {
  echo "Run: huggingface-cli download deepseek-ai/deepseek-coder-1.3b-instruct tokenizer.json tokenizer_config.json" >&2
  exit 1
}
mkdir -p "$OUT"
cp -L "$SNAP/tokenizer.json" "$SNAP/tokenizer_config.json" "$OUT/"
[[ -f "$SNAP/config.json" ]] && cp -L "$SNAP/config.json" "$OUT/"
python3 - <<PY
import json
from pathlib import Path
p = Path("$OUT/tokenizer_config.json")
c = json.loads(p.read_text())
c["tokenizer_class"] = "PreTrainedTokenizerFast"
c.pop("legacy", None)
p.write_text(json.dumps(c, indent=2) + "\n")
print("Wrote", p)
PY
