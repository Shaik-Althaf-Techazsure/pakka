# The vLLM image that serves Patram, with the older transformers that Patram's own model code needs for training.
# Used only by train.sh, with no network. transformers 4.57.1 has known advisories, so do not reuse this image elsewhere.
FROM vllm/vllm-openai:v0.30.0
RUN python3 -m pip install --no-cache-dir "transformers==4.57.1" || uv pip install --system "transformers==4.57.1"
