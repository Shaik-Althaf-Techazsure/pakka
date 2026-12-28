#!/usr/bin/env bash
# Serve Patram 1.5 on one 24 GB NVIDIA L4, using BharatGen's own launch script with smaller memory limits.
#   usage: serve_l4.sh MODEL_DIR [PORT]
# Their defaults reserve a 32,768-token context. At 512 KB per token that is 16 GB on top of 14.5 GB of weights, which
# does not fit in 24 GB. A bill needs far less, so this allows 8,192 tokens, one image per request and 4 requests at a time.
# A page can take 3,680 image tokens and must be processed in one go, hence the batch limit of 4,096.
set -euo pipefail
MODEL=$(cd "${1:?model directory}" && pwd); PORT=${2:-8000}
SRC="$MODEL/vllm_patch/launch_vllm.sh"; OUT="$MODEL/vllm_patch/launch_vllm_l4.sh"
sed -e 's/--max-model-len 32768/--max-model-len 8192 --max-num-seqs 4 --max-num-batched-tokens 4096/' \
    -e 's/--gpu-memory-utilization 0.90/--gpu-memory-utilization 0.94/' \
    -e 's/\\"image\\": 5/\\"image\\": 1/' "$SRC" > "$OUT"
for want in '--max-model-len 8192' '--gpu-memory-utilization 0.94' 'image\": 1'; do
  grep -qF -- "$want" "$OUT" || { echo "the launch script has changed; could not set: $want" >&2; exit 1; }
done
docker rm -f "patram15-vllm-gpu0-$USER" >/dev/null 2>&1 || true
bash "$OUT" 0 "$PORT" "$MODEL"
echo "starting; follow it with: docker logs -f patram15-vllm-gpu0-$USER"
