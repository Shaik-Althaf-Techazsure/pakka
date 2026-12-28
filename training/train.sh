#!/usr/bin/env bash
# Train Patram on made-up GST bills, then write a copy of Patram with the training merged in.
#   usage: train.sh MODEL_DIR WORK_DIR [options of train_lora.py, e.g. --limit 8 for a quick trial]
# Needs Docker, one 24 GB NVIDIA GPU, Pillow and about 16 GB of free disk besides the containers. About one hour on an L4.
# Writes WORK_DIR/bills, WORK_DIR/gst_lora.safetensors (67 MB) and WORK_DIR/Patram-gst (15 GB). If WORK_DIR already holds a
# gst_lora.safetensors, such as the one in this folder, that one is merged without training again.
set -euo pipefail
MODEL=$(cd "${1:?model directory}" && pwd); mkdir -p "${2:?work directory}"; WORK=$(cd "$2" && pwd); shift 2
CODE=$(cd "$(dirname "$0")/.." && pwd)
docker build -t patram-train "$CODE/training"
run() {
  docker run --rm --gpus all --network none --ipc host --user "$(id -u):$(id -g)" --entrypoint python3 \
    -e HOME=/tmp -e HF_HOME=/tmp/hf -e HF_HUB_OFFLINE=1 -e PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True \
    -v "$CODE:/code:ro" -v "$MODEL:/model:ro" -v "$WORK:/work" patram-train "$@"
}
if [ ! -f "$WORK/gst_lora.safetensors" ]; then
  [ -f "$WORK/bills/train.jsonl" ] || python3 "$CODE/training/make_data.py" "$WORK/bills"
  run /code/training/train_lora.py /model /work/bills /work/gst_lora.safetensors "$@"
fi
run /code/training/merge.py /model /work/gst_lora.safetensors /work/Patram-gst
echo "serve it with: bash serve_l4.sh $WORK/Patram-gst 8000"
