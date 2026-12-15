"""Qwen3-VL on your own cloud GPU (Modal), exposed as an OpenAI-compatible API.

The same model family FrameSense runs locally with Ollama, on a GPU that handles many requests at
once. The GPU starts on the first request and stops after a few idle minutes, so you pay per
second of use.

One-time setup:
    pip install modal && modal setup
    modal secret create framesense-vlm VLM_API_KEY=<choose-a-long-random-key>

Deploy:
    modal deploy gpu/qwen_vlm.py

Modal prints a URL like https://<workspace>--framesense-qwen-serve.modal.run
In FrameSense ("AI engine" tab, or backend/.env):
    API address = that URL + /v1      model = qwen-vl      key = the VLM_API_KEY above
and raise FS_AI_PARALLEL (8 is a good start): this server answers several requests at once.

Options (environment variables at deploy time):
    FS_MODAL_MODEL     Hugging Face model id   (default Qwen/Qwen3-VL-8B-Instruct)
    FS_MODAL_GPU       Modal GPU type          (default L4, 24 GB; A10G is faster)
    FS_MODAL_IDLE_MIN  minutes kept warm after the last request (default 5)
"""
import os
import subprocess

import modal

MODEL = os.environ.get("FS_MODAL_MODEL", "Qwen/Qwen3-VL-8B-Instruct")
GPU = os.environ.get("FS_MODAL_GPU", "L4")
IDLE_MINUTES = int(os.environ.get("FS_MODAL_IDLE_MIN", "5"))
PORT = 8000
MINUTES = 60

image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install("vllm==0.21.0", "huggingface_hub[hf_transfer]")
    .env({"HF_HUB_ENABLE_HF_TRANSFER": "1"})
)

# Model weights are downloaded once and kept in a volume, so later cold starts are faster.
hf_cache = modal.Volume.from_name("framesense-hf-cache", create_if_missing=True)
vllm_cache = modal.Volume.from_name("framesense-vllm-cache", create_if_missing=True)

app = modal.App("framesense-qwen")


@app.function(
    image=image,
    gpu=GPU,
    scaledown_window=IDLE_MINUTES * MINUTES,
    timeout=20 * MINUTES,
    volumes={"/root/.cache/huggingface": hf_cache, "/root/.cache/vllm": vllm_cache},
    secrets=[modal.Secret.from_name("framesense-vlm")],
)
@modal.concurrent(max_inputs=16)
@modal.web_server(port=PORT, startup_timeout=15 * MINUTES)
def serve() -> None:
    cmd = [
        "vllm", "serve", MODEL,
        "--served-model-name", "qwen-vl",
        "--host", "0.0.0.0",
        "--port", str(PORT),
        "--api-key", os.environ["VLM_API_KEY"],
        "--max-model-len", "16384",
        "--limit-mm-per-prompt", '{"image": 8}',   # short sequences of up to 8 frames
        "--gpu-memory-utilization", "0.92",
    ]
    subprocess.Popen(cmd)
