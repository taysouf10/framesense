"""FrameSense on your own cloud GPUs (Modal): the vision-language model and the people detector.

Two services, both asleep until called and billed per second while awake, never more than one
machine each:

    serve    Qwen3-VL 30B behind an OpenAI-compatible API (vLLM), on an 80 GB GPU
    detect   finds and tracks people on every frame of an uploaded video (YOLO), on a small GPU

Deploy with the helper, which also creates the key and prints what to paste in FrameSense:
    ./scripts/modal-deploy.sh

Or by hand:
    pip install modal && modal setup
    modal secret create framesense-vlm VLM_API_KEY=<a-long-random-key>
    modal deploy gpu/qwen_vlm.py

Modal prints two URLs: ...--framesense-qwen-serve...modal.run and ...--framesense-qwen-detect...modal.run
In FrameSense, "AI engine" tab:  API address = the "serve" URL,  model = qwen-vl,  key = the VLM_API_KEY above.
FrameSense finds the "detect" service by itself from that address.

Options (environment variables at deploy time):
    FS_MODAL_MODEL       Hugging Face model id   (default Qwen/Qwen3-VL-30B-A3B-Instruct, 62 GB)
    FS_MODAL_GPU         GPU of the model        (default A100-80GB)
                         The smaller Qwen/Qwen3-VL-8B-Instruct runs on an L40S (48 GB) and wakes faster,
                         but misses most concealment gestures on security footage: on the same store
                         video it flagged 1 theft where the 30B model flagged more than 5.
                         Economy: Qwen/Qwen3-VL-30B-A3B-Instruct-FP8 (the same model stored in 8 bits,
                         32 GB) on an L40S, about 22% cheaper per second and half as much to load at
                         each wake-up. `./scripts/modal-deploy.sh --economy` deploys it; scan your
                         reference video afterwards to check it finds the same thefts.
    FS_MODAL_DETECT_GPU  GPU of the detector     (default L4)
    FS_MODAL_DETECT_IDLE_MIN  minutes the detector stays awake after its last request (default 2)
    FS_MODAL_IDLE_MIN    minutes kept awake after the last request (default 5; keep FS_VLM_IDLE_MIN equal)
"""
import os
import subprocess
import threading
from pathlib import Path

import modal

MODEL = os.environ.get("FS_MODAL_MODEL", "Qwen/Qwen3-VL-30B-A3B-Instruct")
GPU = os.environ.get("FS_MODAL_GPU", "A100-80GB")
DETECT_GPU = os.environ.get("FS_MODAL_DETECT_GPU", "L4")
DETECT_IDLE_MINUTES = int(os.environ.get("FS_MODAL_DETECT_IDLE_MIN", "2"))   # it restarts quickly: no need to keep it
BACKEND = Path(__file__).resolve().parent.parent / "backend"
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
@modal.web_server(port=PORT, startup_timeout=30 * MINUTES)   # the very first start also downloads 62 GB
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


# ---------------------------------------------------------------- people detection

# The detector is FrameSense's own code (backend/app/vision.py and detect_service.py), with the same
# library versions as the application, so a scan finds the same people wherever it runs.
detect_image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("ffmpeg", "libgl1", "libglib2.0-0")
    .pip_install("ultralytics==8.4.234", "lap>=0.5.12", "fastapi>=0.115", "pydantic-settings>=2.4")
    .run_commands(
        "mkdir -p /models && cd /models && "
        "python -c \"from ultralytics import YOLO; YOLO('yolo11m.pt'); YOLO('yolo11n-pose.pt')\"")
    .env({"FS_YOLO_MODEL": "/models/yolo11m.pt", "FS_POSE_MODEL": "/models/yolo11n-pose.pt",
          "FS_DATA_DIR": "/tmp/framesense", "YOLO_CONFIG_DIR": "/tmp/ultralytics"})
    .add_local_dir(BACKEND / "app", "/root/app", ignore=["__pycache__", "*.pyc"])
)


@app.function(
    image=detect_image,
    gpu=DETECT_GPU,
    min_containers=0,
    max_containers=1,                         # a scan keeps talking to the machine that holds its results
    scaledown_window=DETECT_IDLE_MINUTES * MINUTES,
    timeout=60 * MINUTES,
    secrets=[modal.Secret.from_name("framesense-vlm")],
)
@modal.concurrent(max_inputs=32)              # the upload, then short progress requests while the GPU works
@modal.asgi_app()
def detect():
    from app.detect_service import create_app

    return create_app(os.environ["VLM_API_KEY"])
