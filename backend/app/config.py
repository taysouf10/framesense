"""Configuration, read from environment variables prefixed FS_ (or a .env file)."""
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


APP_VERSION = "7"   # shown in the interface; see "Versions and rollback" in the README


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FS_", env_file=".env", extra="ignore")

    data_dir: Path = Path("data")
    yolo_model: str = "yolo11s.pt"           # person detector (yolo11m.pt is more reliable on hard CCTV views)
    pose_model: str = "yolo11n-pose.pt"      # only run on cameras that have a fall rule
    detect_imgsz: int = 640
    device: str = "auto"            # auto (NVIDIA GPU, then Apple GPU, then CPU) | cpu | cuda | cuda:0 | mps
    analysis_fps: float = 6.0       # live cameras: frames analysed per second and per camera
    scan_fps: float = 0.0           # uploaded videos: frames per second of video to scan; 0 = every frame
    ai_parallel: int = 4            # AI requests running at the same time
    detect_url: str = ""            # people-detection service on a GPU; empty = deduced from the model server's address
    remote_detect: bool = True      # uploaded videos: detect people on the GPU service when there is one
    store_fps: float = 10.0         # GPU scans: images per second of video kept for the model, extracts and the live view
    # Prices used for the cost shown after each scan (Modal list prices, per second awake)
    price_model_gpu_s: float = 0.000694     # A100 80 GB; 0.000542 for the L40S of the economy deployment
    price_detect_gpu_s: float = 0.000222    # L4
    price_api_in_per_m: float = 0.15        # what a pay-per-use provider charges per million tokens read...
    price_api_out_per_m: float = 0.60       # ...and written, to compare with your own GPU
    reset_token: str = ""           # change its value to delete all videos, rules and alerts once, at the next start
    vlm_idle_min: float = 5.0       # the model server goes back to sleep after this many idle minutes
    vlm_wake_timeout_s: float = 1800.0   # how long a wake-up may take before it is reported as failed
    detect_conf: float = 0.25
    clip_seconds: float = 10.0      # length of the video extract saved with an alert
    live_width: int = 960           # width of the annotated live view

    # Demo mode: stop all analysis after this many minutes with no interface open, and resume when one
    # opens. 0 = never pause (use 0 for a real deployment that must watch cameras around the clock).
    idle_pause_min: float = 0

    # Access control: when set, the interface asks for this password (use it for any public deployment)
    password: str = ""
    # Folder holding the built web interface, served by the backend in single-container deployments
    static_dir: str = ""

    # Multimodal AI (any OpenAI-compatible endpoint: vLLM on Modal, Ollama, ...)
    vlm_base_url: str = ""          # e.g. https://<workspace>--framesense-qwen-serve.modal.run/v1
    vlm_api_key: str = ""
    vlm_model: str = "qwen-vl"
    ai_env_only: bool = False       # True: ignore AI settings saved in the interface, use only the FS_VLM_* variables
    vlm_timeout_s: float = 240.0    # generous: a cold start on a serverless GPU takes minutes

    @property
    def videos_dir(self) -> Path:
        return self.data_dir / "videos"

    @property
    def media_dir(self) -> Path:
        return self.data_dir / "media"

    @property
    def refs_dir(self) -> Path:
        return self.data_dir / "refs"

    def ensure_dirs(self) -> None:
        for d in (self.data_dir, self.videos_dir, self.media_dir, self.refs_dir):
            d.mkdir(parents=True, exist_ok=True)


settings = Settings()
