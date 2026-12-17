"""Event management: qualification, snapshot and video extract, persistence, notification."""
from __future__ import annotations

import logging
import subprocess
import threading
import time
import uuid

import cv2
import numpy as np

from .config import settings
from .db import Alert, session
from .hub import hub

log = logging.getLogger("framesense.events")


def write_clip(frames: list[bytes], fps: float, path) -> bool:
    """Encode JPEG frames to a browser-playable H.264 MP4 with ffmpeg."""
    if not frames:
        return False
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "image2pipe", "-vcodec", "mjpeg",
           "-framerate", f"{max(fps, 1):.2f}", "-i", "-",
           "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
           "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-movflags", "+faststart", str(path)]
    try:
        proc = subprocess.run(cmd, input=b"".join(frames), capture_output=True, timeout=120)
        if proc.returncode != 0:
            log.warning("ffmpeg failed: %s", proc.stderr.decode(errors="ignore")[:300])
        return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning("clip not written: %s", e)
        return False


def create_alert(*, rule, camera_id: int, video_time: float, snapshot: np.ndarray,
                 clip_frames: list[bytes], clip_fps: float, details: dict, ai: dict | None) -> Alert:
    d = rule.definition
    # unique even when several alerts are raised in the same millisecond by parallel checks
    stamp = f"{int(time.time() * 1000)}_{camera_id}_{rule.id}_{uuid.uuid4().hex[:6]}"
    snap_name = f"{stamp}.jpg"
    cv2.imwrite(str(settings.media_dir / snap_name), snapshot, [cv2.IMWRITE_JPEG_QUALITY, 88])

    alert = Alert(
        rule_id=rule.id, camera_id=camera_id, use_case=rule.use_case,
        title=d.message or rule.name, severity=d.severity,
        requires_review=d.requires_review, video_time=round(video_time, 1),
        snapshot=snap_name, details=details, ai=ai,
    )
    with session() as s:
        s.add(alert)
        s.commit()
        s.refresh(alert)
    hub.publish({"type": "alert", "alert": alert.model_dump(mode="json")})
    log.info("ALERT %s cam=%s %s", rule.use_case, camera_id, alert.title)

    def _clip() -> None:
        name = f"{stamp}.mp4"
        if write_clip(clip_frames, clip_fps, settings.media_dir / name):
            with session() as s:
                row = s.get(Alert, alert.id)
                if row:
                    row.clip = name
                    s.add(row)
                    s.commit()
            hub.publish({"type": "alert_clip", "id": alert.id, "clip": name})

    threading.Thread(target=_clip, daemon=True).start()
    return alert
