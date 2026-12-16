"""Qwen3-VL on your own cloud GPU (Modal), exposed as an OpenAI-compatible API.

The GPU sleeps when nobody calls it: it starts on the first request ("Wake GPU" in FrameSense, or
the start of a scan), stops after FS_MODAL_IDLE_MIN idle minutes, and is billed per second in between.
Never more than one GPU runs at a time.

Deploy with the helper, which also creates the key and prints what to paste in FrameSense:
    ./scripts/modal-deploy.sh

Or by hand:
    pip install modal && modal setup
    modal secret create framesense-vlm VLM_API_KEY=<a-long-random-key>
    modal deploy gpu/qwen_vlm.py

Modal prints a URL like https://<workspace>--framesense-qwen-serve.modal.run
In FrameSense, "AI engine" tab:  API address = that URL,  model = qwen-vl,  key = the VLM_API_KEY above.

Options (environment variables at deploy time):
    FS_MODAL_MODEL     Hugging Face model id   (default Qwen/Qwen3-VL-8B-Instruct)
    FS_MODAL_GPU       Modal GPU type          (default L40S, 48 GB. A 24 GB GPU such as L4 is too
                       small: the model takes 16.7 GB and too little is left to answer requests)
    FS_MODAL_IDLE_MIN  minutes kept awake after the last request (default 5; keep FS_VLM_IDLE_MIN equal)
"""
import os
import subprocess
import threading

import modal

MODEL = os.environ.get("FS_MODAL_MODEL", "Qwen/Qwen3-VL-8B-Instruct")
GPU = os.environ.get("FS_MODAL_GPU", "L40S")
IDLE_MINUTES = int(os.environ.get("FS_MODAL_IDLE_MIN", "5"))
PORT = 8000
MINUTES = 60

# Same image recipe and vLLM version as Modal's own vLLM example.
image = (
    modal.Image.from_registry("nvidia/cuda:12.9.0-devel-ubuntu22.04", add_python="3.12")
    .entrypoint([])
    .uv_pip_install("vllm==0.21.0", "transformers==5.8.1")
    .env({"HF_XET_HIGH_PERFORMANCE": "1"})   # faster download of the model weights
)

# The model weights are downloaded once and kept in a volume, so later starts only load them.
hf_cache = modal.Volume.from_name("framesense-hf-cache", create_if_missing=True)
vllm_cache = modal.Volume.from_name("framesense-vllm-cache", create_if_missing=True)

app = modal.App("framesense-qwen")


@app.function(
    image=image,
    gpu=GPU,
    min_containers=0,                         # nothing runs, and nothing is billed, while idle
    max_containers=1,                         # never more than one GPU, whatever the number of requests
    scaledown_window=IDLE_MINUTES * MINUTES,  # asleep again after this long without a request
    timeout=20 * MINUTES,
    volumes={"/root/.cache/huggingface": hf_cache, "/root/.cache/vllm": vllm_cache},
    secrets=[modal.Secret.from_name("framesense-vlm")],
)
@modal.concurrent(max_inputs=32)              # requests handled at once by the one GPU (vLLM batches them)
@modal.web_server(port=PORT, startup_timeout=15 * MINUTES)
def serve() -> None:
    cmd = [
        "vllm", "serve", MODEL,
        "--served-model-name", "qwen-vl",
        "--host", "0.0.0.0",
        "--port", str(PORT),
        "--max-model-len", "8192",                 # 8 frames and the question fit several times over
        "--limit-mm-per-prompt", '{"image": 8}',   # short sequences of up to 8 frames
        "--gpu-memory-utilization", "0.92",
        "--max-cudagraph-capture-size", "32",      # as many requests at once as we send: a faster start
    ]
    # The access key goes through the environment, not the command line, so vLLM does not print it in its logs.
    process = subprocess.Popen(cmd, env={**os.environ, "VLLM_API_KEY": os.environ["VLM_API_KEY"]})

    def stop_container_if_server_dies() -> None:
        code = process.wait()
        print(f"vLLM stopped (exit code {code}): stopping this container instead of leaving a GPU idle", flush=True)
        os._exit(1)

    threading.Thread(target=stop_container_if_server_dies, daemon=True).start()
