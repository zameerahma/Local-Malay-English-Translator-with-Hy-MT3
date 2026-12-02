#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
CPU_THREADS=$(nproc)
if (( CPU_THREADS > 4 )); then CPU_THREADS=4; fi
exec vendor/llama.cpp/build/bin/llama-server \
  --model models/Hy-MT3-1.8B-Q4_K_M.gguf \
  --alias hy-mt3 --host 127.0.0.1 --port 8081 \
  --jinja --ctx-size 4096 --parallel 1 --threads "$CPU_THREADS" \
  --batch-size 128 --ubatch-size 128 --n-gpu-layers 0 \
  --cache-ram 0

