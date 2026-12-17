"""People detection as a service: a whole video in, every person on every frame out.

Runs next to a GPU (Modal, see gpu/qwen_vlm.py). FrameSense uploads a recorded video once, then
polls for the people found on each frame while the GPU works through the file, frame by frame.
The requests are all short, so nothing depends on a long-lived connection:

    POST   /jobs?width=960&pose=0     body = the video file     ->  {"job": "..."}
    GET    /jobs/{job}?after=0                                   ->  progress + frames found since `after`
    DELETE /jobs/{job}                                           ->  stop early
    GET    /health

Frames are numbered from 1 in reading order, the same numbering FrameSense uses when it replays
the file. Boxes are in pixels of the frame reduced to `width`.
"""
from __future__ import annotations

import logging
import os
import queue
import tempfile
import threading
import time
import uuid

import cv2
from fastapi import FastAPI, HTTPException, Request

from .config import settings
from .vision import Detector, resolve_device

log = logging.getLogger("framesense.detect")
BATCH = 32
KEEP_DONE_S = 600          # a finished job can still be read for this long


class Job:
    def __init__(self, path: str, width: int, pose: bool, step: int = 1) -> None:
        self.id = uuid.uuid4().hex[:16]
        self.path, self.width, self.pose, self.step = path, width, pose, max(step, 1)
        self.state = "running"                 # running | done | error | cancelled
        self.error = ""
        self.fps, self.total, self.frames = 0.0, 0, 0
        self.size = (0, 0)                     # width, height of the reduced frame
        self.items: list[list] = []            # [frame number, [[id, x1, y1, x2, y2, confidence, fallen], ...]]
        self.lock = threading.Lock()
        self.cancel = threading.Event()
        self.read = 0                          # frames read from the file
        self.started = time.monotonic()
        self.ended: float | None = None

    def view(self, after: int) -> dict:
        with self.lock:
            items = self.items[after:]
            return {"state": self.state, "error": self.error, "fps": self.fps, "total": self.total,
                    "frames": self.frames, "width": self.size[0], "height": self.size[1],
                    "items": items, "next": after + len(items),
                    "elapsed_s": round((self.ended or time.monotonic()) - self.started, 1)}


def _fit(frame, width: int):
    h, w = frame.shape[:2]
    if w > width:
        frame = cv2.resize(frame, (width, int(h * width / w)), interpolation=cv2.INTER_AREA)
    return frame


def _run(job: Job, gpu_lock: threading.Lock) -> None:
    cap = cv2.VideoCapture(job.path, cv2.CAP_FFMPEG)
    frames: queue.Queue = queue.Queue(maxsize=BATCH * 4)
    reader: threading.Thread | None = None
    try:
        if not cap.isOpened():
            raise RuntimeError("the video cannot be read")
        fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        job.fps = fps if 1 <= fps <= 120 else 25.0
        job.total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        detector = Detector(track_fps=job.fps / job.step)

        def read() -> None:                    # decoding runs alongside the GPU, not in turn with it
            number = 0                         # frames are numbered from 1; with a step, 1, 1+step, ... are looked at
            try:
                while not job.cancel.is_set():
                    if number % job.step == 0:
                        ok, frame = cap.read()
                        if ok:
                            frames.put((number + 1, _fit(frame, job.width)))
                    else:
                        ok = cap.grab()        # skipped frame: moved past without building the picture
                    if not ok:
                        break
                    number += 1
            finally:
                job.read = number
                frames.put(None)

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        number, ended = 0, False
        while not ended and not job.cancel.is_set():
            batch, numbers = [], []
            while len(batch) < BATCH:
                item = frames.get()
                if item is None:
                    ended = True
                    break
                numbers.append(item[0])
                batch.append(item[1])
            if not batch:
                break
            if not job.size[0]:
                job.size = (batch[0].shape[1], batch[0].shape[0])
            with gpu_lock:
                found = detector.detect_batch(batch, with_pose=job.pose)
            new = []
            for number, people in zip(numbers, found):
                if people:
                    new.append([number, [[p.tid, *(round(v, 1) for v in p.box), round(p.conf, 2), int(p.fallen)]
                                         for p in people]])
            with job.lock:
                job.items.extend(new)
                job.frames = number
        with job.lock:
            job.state = "cancelled" if job.cancel.is_set() else "done"
            number = max(number, job.read)       # the frames after the last one looked at are covered too
            job.frames = number
            job.total = job.total or number
        log.info("job %s: %s, %d frames in %.1f s", job.id, job.state, number, time.monotonic() - job.started)
    except Exception as e:  # reported to the caller, who falls back or stops with the reason
        log.exception("job %s failed", job.id)
        with job.lock:
            job.state, job.error = "error", str(e)
    finally:
        job.ended = time.monotonic()
        job.cancel.set()                       # releases the reader if it is still going
        try:
            while True:
                frames.get_nowait()
        except queue.Empty:
            pass
        if reader:
            reader.join(timeout=5)
        cap.release()
        try:
            os.unlink(job.path)
        except OSError:
            pass


def create_app(api_key: str = "") -> FastAPI:
    app = FastAPI(title="FrameSense people detection")
    jobs: dict[str, Job] = {}
    gpu_lock = threading.Lock()                # one batch on the GPU at a time, whatever the number of jobs

    def check(request: Request) -> None:
        if api_key and request.headers.get("authorization") != f"Bearer {api_key}":
            raise HTTPException(401, "Unauthorized")

    def purge() -> None:
        now = time.monotonic()
        for key in [k for k, j in jobs.items() if j.ended and now - j.ended > KEEP_DONE_S]:
            jobs.pop(key, None)

    @app.get("/health")
    def health(request: Request) -> dict:
        check(request)
        return {"ok": True, "device": resolve_device(), "model": os.path.basename(settings.yolo_model),
                "jobs": sum(1 for j in jobs.values() if j.state == "running")}

    @app.post("/jobs")
    async def create(request: Request, width: int = 960, pose: int = 0, step: int = 1) -> dict:
        check(request)
        purge()
        fd, path = tempfile.mkstemp(suffix=".video")
        size = 0
        with os.fdopen(fd, "wb") as out:
            async for chunk in request.stream():
                out.write(chunk)
                size += len(chunk)
        if size == 0:
            os.unlink(path)
            raise HTTPException(400, "Empty video")
        job = Job(path, max(160, min(width, 1920)), bool(pose), max(1, min(step, 30)))
        jobs[job.id] = job
        threading.Thread(target=_run, args=(job, gpu_lock), name=f"detect-{job.id}", daemon=True).start()
        log.info("job %s: %.1f MB received", job.id, size / 1e6)
        return {"job": job.id}

    @app.get("/jobs/{job_id}")
    def read(job_id: str, request: Request, after: int = 0) -> dict:
        check(request)
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "Unknown job (the detection server may have restarted)")
        return job.view(max(after, 0))

    @app.delete("/jobs/{job_id}")
    def cancel(job_id: str, request: Request) -> dict:
        check(request)
        job = jobs.get(job_id)
        if job:
            job.cancel.set()
        return {"ok": True}

    return app
