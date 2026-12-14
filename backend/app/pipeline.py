"""Per-camera processing chain: ingestion -> vision -> rules -> AI -> events."""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np
from sqlmodel import select

from . import ai_gateway, events
from .config import settings
from .db import Camera, Rule, session
from .hub import hub
from .rules.engine import ActiveRule, Candidate, Observation, PersonObs, RuleEngine
from .rules.presets import apply_current_tuning, preset_name
from .rules.schema import RuleDef, VlmStep
from .vision import (Detector, Person, annotate, assign_zones, zone_difference,
                     zone_occluded, zone_rect, zone_reference)

log = logging.getLogger("framesense.pipeline")
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
ai_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="ai")


def ref_path(camera_id: int, zone: str):
    return settings.refs_dir / f"{camera_id}_{re.sub(r'[^A-Za-z0-9_-]', '_', zone)}.png"


def preview_path(camera_id: int):
    return settings.refs_dir / f"preview_{camera_id}.jpg"


def fit_frame(frame: np.ndarray) -> np.ndarray:
    """Every frame is analysed at this size, so previews and references must use it too."""
    h, w = frame.shape[:2]
    if w > settings.live_width:
        frame = cv2.resize(frame, (settings.live_width, int(h * settings.live_width / w)),
                           interpolation=cv2.INTER_AREA)
    return frame


def make_preview(camera_id: int, source: str) -> np.ndarray | None:
    """Save the first frame of a recorded video, so zones can be drawn before the analysis starts."""
    cap = _open(source)
    try:
        ok, frame = cap.read() if cap.isOpened() else (False, None)
    finally:
        cap.release()
    if not ok:
        return None
    frame = fit_frame(frame)
    cv2.imwrite(str(preview_path(camera_id)), frame, [cv2.IMWRITE_JPEG_QUALITY, 88])
    return frame


def _open(source: str) -> cv2.VideoCapture:
    params = [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 10000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 10000]
    return cv2.VideoCapture(source, cv2.CAP_FFMPEG, params)


def probe_source(source: str) -> dict:
    """Try to read one frame; used by the 'test connection' button."""
    cap = _open(source)
    try:
        ok, frame = cap.read() if cap.isOpened() else (False, None)
        if not ok:
            return {"ok": False, "detail": "Stream unreachable or no frame received"}
        return {"ok": True, "width": frame.shape[1], "height": frame.shape[0],
                "fps": round(cap.get(cv2.CAP_PROP_FPS) or 0, 1)}
    finally:
        cap.release()


class CameraWorker(threading.Thread):
    def __init__(self, camera: Camera) -> None:
        super().__init__(daemon=True, name=f"camera-{camera.id}")
        self.cam_id = camera.id
        self.kind, self.source, self.loop = camera.kind, camera.source, camera.loop
        self.zones: list[dict] = list(camera.zones or [])
        self.engine = RuleEngine()
        self.detector: Detector | None = None
        self.stop_event = threading.Event()
        self.latest_jpeg: bytes | None = None
        self.latest_frame: np.ndarray | None = None
        self.frame_seq = 0
        self.ring: deque[tuple[float, bytes, dict[int, tuple]]] = deque()
        self.refs: dict[str, np.ndarray] = {}
        self.diff_zones: set[str] = set()
        self.need_pose = False
        self._ai_backoff_until = 0.0
        self.zone_diff: dict[str, float | None] = {}
        self._last_diff_t = float("-inf")
        self._last_stats = 0.0
        self._fps = 0.0
        self._last_wall = None
        self.status: dict = {"camera_id": self.cam_id, "state": "starting", "fps": 0.0,
                             "persons": 0, "zones": {}, "t": 0.0, "detail": ""}
        self.reload_rules()
        self.load_refs()

    # ------------------------------------------------------------ configuration

    def reload_rules(self) -> None:
        with session() as s:
            rows = s.exec(select(Rule).where(Rule.camera_id == self.cam_id, Rule.enabled == True)).all()  # noqa: E712
        active = []
        for r in rows:
            try:
                definition = apply_current_tuning(r.use_case, RuleDef.model_validate(r.definition))
                active.append(ActiveRule(r.id, preset_name(r.use_case, r.name), r.use_case, definition))
            except Exception as e:
                log.warning("rule %s ignored: %s", r.id, e)
        self.engine.set_rules(active)
        self.diff_zones = {c.zone for r in active for c in r.definition.conditions
                           if c.metric == "zone_diff" and c.zone}
        self.need_pose = any(c.metric == "fallen_count" for r in active for c in r.definition.conditions)

    def load_refs(self) -> None:
        self.refs = {}
        for z in self.zones:
            p = ref_path(self.cam_id, z["name"])
            if p.exists():
                self.refs[z["name"]] = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)

    def set_zones(self, zones: list[dict]) -> None:
        self.zones = list(zones)
        self.load_refs()

    def capture_reference(self, zone_name: str) -> bool:
        frame = self.latest_frame
        zone = next((z for z in self.zones if z["name"] == zone_name), None)
        if frame is None or zone is None:
            return False
        ref = zone_reference(frame, zone)
        cv2.imwrite(str(ref_path(self.cam_id, zone_name)), ref)
        self.refs[zone_name] = ref
        return True

    # ------------------------------------------------------------ main loop

    def run(self) -> None:
        try:
            self.detector = Detector()
        except Exception as e:  # model missing, torch problem...
            log.exception("detector failed")
            self._set_state("error", f"Vision model unavailable: {e}")
            return
        backoff = 2.0
        while not self.stop_event.is_set():
            cap = _open(self.source)
            if not cap.isOpened():
                cap.release()
                self._set_state("reconnecting", "Source unreachable, trying again…")
                self.stop_event.wait(backoff)
                backoff = min(backoff * 2, 30)
                continue
            backoff = 2.0
            self._set_state("running", "")
            try:
                finished = self._run_file(cap) if self.kind == "file" else self._run_live(cap)
            except Exception as e:
                log.exception("camera %s crashed", self.cam_id)
                self._set_state("reconnecting", f"Error: {e}")
                finished = False
                self.stop_event.wait(2)
            finally:
                cap.release()
            if finished:
                self._set_state("finished", "End of the video")
                self._mark_finished()
                return
            if not self.stop_event.is_set() and self.kind != "file":
                self._set_state("reconnecting", "Stream interrupted, reconnecting…")
        self._set_state("stopped", "")

    def _run_file(self, cap: cv2.VideoCapture) -> bool:
        """Recorded video, played at real-time pace. Returns True when it ended for good."""
        src_fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        if not 1 <= src_fps <= 120:
            src_fps = 25.0
        step = max(1, round(src_fps / settings.analysis_fps))
        offset, index, wall0 = 0.0, 0, time.monotonic()
        while not self.stop_event.is_set():
            for _ in range(step - 1):
                cap.grab()
            ok, frame = cap.read()
            index += step
            if not ok:
                if not self.loop or index <= step:
                    return True
                offset += index / src_fps        # keep time monotonic across loops
                index = 0
                cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                self.engine.reset()
                self.detector.reset()
                self.ring.clear()
                continue
            t = offset + index / src_fps
            self._process(frame, t)
            delay = wall0 + t - time.monotonic()
            if delay > 0:
                self.stop_event.wait(delay)
            elif delay < -2:                     # slower than real time: do not accumulate debt
                wall0 = time.monotonic() - t
        return False

    def _run_live(self, cap: cv2.VideoCapture) -> bool:
        """Live stream: a grabber keeps only the newest frame so analysis never lags."""
        latest: dict = {"frame": None, "at": time.monotonic(), "n": 0}
        alive = threading.Event()
        alive.set()

        def grab() -> None:
            while alive.is_set() and not self.stop_event.is_set():
                ok, frame = cap.read()
                if not ok:
                    time.sleep(0.05)
                    continue
                latest.update(frame=frame, at=time.monotonic(), n=latest["n"] + 1)

        grabber = threading.Thread(target=grab, daemon=True)
        grabber.start()
        period, seen = 1.0 / settings.analysis_fps, 0
        try:
            while not self.stop_event.is_set():
                tick = time.monotonic()
                if tick - latest["at"] > 8:      # nothing received: reconnect
                    return False
                if latest["n"] != seen:
                    seen = latest["n"]
                    self._process(latest["frame"], tick)
                self.stop_event.wait(max(period - (time.monotonic() - tick), 0.005))
        finally:
            alive.clear()
            grabber.join(timeout=12)
        return False

    # ------------------------------------------------------------ one frame

    def _process(self, frame: np.ndarray, t: float) -> None:
        frame = fit_frame(frame)
        h, w = frame.shape[:2]
        zones = self.zones
        people = self.detector.detect(frame, with_pose=self.need_pose)
        assign_zones(people, zones, w, h)
        counts = {z["name"]: sum(1 for p in people if z["name"] in p.zones) for z in zones}

        if self.diff_zones and t - self._last_diff_t >= 1.0:
            self._last_diff_t = t
            for z in zones:
                name = z["name"]
                if name not in self.diff_zones:
                    continue
                ref = self.refs.get(name)
                if ref is None:
                    self.zone_diff[name] = None
                elif not zone_occluded(people, z, w, h):   # keep last value while someone is in front
                    self.zone_diff[name] = zone_difference(frame, z, ref)

        obs = Observation(t, [PersonObs(p.tid, p.zones, p.fallen) for p in people], dict(self.zone_diff))
        candidates = self.engine.evaluate(obs)

        ok, raw = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
        self.ring.append((t, raw.tobytes(), {p.tid: p.box for p in people}))
        while self.ring and t - self.ring[0][0] > settings.clip_seconds:
            self.ring.popleft()
        annotated = annotate(frame, people, zones, counts)
        ok, live = cv2.imencode(".jpg", annotated, [cv2.IMWRITE_JPEG_QUALITY, 75])
        self.latest_frame, self.latest_jpeg = frame, live.tobytes()
        self.frame_seq += 1

        for c in candidates:
            self._on_candidate(c, annotated, people)

        now = time.monotonic()
        if self._last_wall is not None:
            self._fps = 0.9 * self._fps + 0.1 / max(now - self._last_wall, 1e-3)
        self._last_wall = now
        self.status.update(fps=round(self._fps, 1), persons=len(people), zones=counts, t=round(t, 1),
                           zone_diff={k: (None if v is None else round(v, 2)) for k, v in self.zone_diff.items()})
        if now - self._last_stats >= 1.0:
            self._last_stats = now
            hub.publish({"type": "stats", **self.status})

    # ------------------------------------------------------------ events

    def _clip(self) -> tuple[list[bytes], float]:
        entries = list(self.ring)
        span = entries[-1][0] - entries[0][0] if len(entries) > 1 else 0
        return [e[1] for e in entries], (len(entries) - 1) / span if span > 0 else settings.analysis_fps

    def _on_candidate(self, c: Candidate, annotated: np.ndarray, people: list[Person]) -> None:
        d = c.rule.definition
        frames, fps = self._clip()
        details = {"metrics": c.metrics, "held_s": c.held_s, "subject": c.subject}
        fire = lambda ai: events.create_alert(  # noqa: E731
            rule=c.rule, camera_id=self.cam_id, video_time=c.t, snapshot=annotated,
            clip_frames=frames, clip_fps=fps, details=details, ai=ai)
        if not c.needs_vlm:
            fire(None)
        elif ai_gateway.ai_configured() and time.monotonic() >= self._ai_backoff_until:
            images = self._vlm_images(d.vlm, c.subject)
            ai_pool.submit(self._vlm_job, c, images, fire)
        elif d.vlm.required:
            self.engine.vlm_result(c.rule.id, False, c.t)
            self.status["detail"] = f'Rule "{c.rule.name}" is waiting: AI engine unavailable'
        else:
            self.engine.vlm_result(c.rule.id, True, c.t, c.subject)
            fire({"skipped": True, "explanation": "AI engine unavailable: alert not confirmed by the AI"})

    def _vlm_job(self, c: Candidate, images: list[np.ndarray], fire) -> None:
        v = c.rule.definition.vlm
        try:
            result = ai_gateway.analyze(v.prompt, images)
        except ai_gateway.AIError as e:
            log.warning("AI analysis failed (pausing AI requests for 30 s): %s", e)
            self._ai_backoff_until = time.monotonic() + 30   # do not hammer an engine that is rejecting us
            self.engine.vlm_result(c.rule.id, not v.required, c.t, c.subject)
            hub.publish({"type": "ai_check", "camera_id": self.cam_id, "rule": c.rule.name,
                         "use_case": c.rule.use_case, "error": str(e)})
            if not v.required:
                fire({"error": str(e), "explanation": "AI analysis failed: alert not confirmed by the AI"})
            return
        self.status["detail"] = ""
        positive = result["detected"] and result["confidence"] >= v.min_confidence
        log.info("AI check %s cam=%s t=%.1f person=%s -> %s (detected=%s conf=%.2f, %s img, %.1fs) %s",
                 c.rule.use_case, self.cam_id, c.t, c.subject, "ALERT" if positive else "nothing",
                 result["detected"], result["confidence"], result["images"], result["latency_s"],
                 result["explanation"][:160])
        self.engine.vlm_result(c.rule.id, positive, c.t, c.subject)
        hub.publish({"type": "ai_check", "camera_id": self.cam_id, "rule": c.rule.name,
                     "use_case": c.rule.use_case, "positive": positive, **result})
        if positive:
            fire(result)

    def _vlm_images(self, v: VlmStep, subject: int | None) -> list[np.ndarray]:
        entries = list(self.ring)
        if not entries:
            return []
        t_end = entries[-1][0]
        window = [e for e in entries if t_end - e[0] <= max(v.span_s, 0.01)] or entries[-1:]
        if v.frames == 1 or len(window) == 1:
            picked = window[-1:]
        else:
            idx = np.linspace(0, len(window) - 1, min(v.frames, len(window))).round().astype(int)
            picked = [window[i] for i in dict.fromkeys(idx.tolist())]
        images = [cv2.imdecode(np.frombuffer(e[1], np.uint8), cv2.IMREAD_COLOR) for e in picked]
        h, w = images[0].shape[:2]
        rect = None
        if v.scope == "zone":
            zone = next((z for z in self.zones if z["name"] == v.zone), None)
            if zone:
                rect = zone_rect(zone, w, h, margin=0.1)
        elif v.scope == "person" and subject is not None:
            boxes = [e[2][subject] for e in picked if subject in e[2]]
            if boxes:  # one stable crop covering the person over the whole sequence
                x1, y1 = min(b[0] for b in boxes), min(b[1] for b in boxes)
                x2, y2 = max(b[2] for b in boxes), max(b[3] for b in boxes)
                mx, my = (x2 - x1) * 0.3, (y2 - y1) * 0.15
                rect = (int(max(x1 - mx, 0)), int(max(y1 - my, 0)), int(min(x2 + mx, w)), int(min(y2 + my, h)))
        if rect and rect[2] - rect[0] > 8 and rect[3] - rect[1] > 8:
            images = [img[rect[1]:rect[3], rect[0]:rect[2]] for img in images]
        return images

    def _mark_finished(self) -> None:
        """A video that played to its end is no longer 'on': it waits for the user to start it again."""
        with session() as s:
            cam = s.get(Camera, self.cam_id)
            if cam and cam.enabled:
                cam.enabled = False
                s.add(cam)
                s.commit()
        hub.publish({"type": "changed", "scope": "cameras"})

    def _set_state(self, state: str, detail: str) -> None:
        self.status.update(state=state, detail=detail)
        hub.publish({"type": "stats", **self.status})

    def stop(self) -> None:
        self.stop_event.set()


class PipelineManager:
    def __init__(self) -> None:
        self.workers: dict[int, CameraWorker] = {}
        self.lock = threading.Lock()

    def start(self, camera: Camera) -> None:
        with self.lock:
            old = self.workers.pop(camera.id, None)
            if old:
                old.stop()
            worker = CameraWorker(camera)
            self.workers[camera.id] = worker
            worker.start()

    def stop(self, camera_id: int) -> None:
        with self.lock:
            worker = self.workers.pop(camera_id, None)
        if worker:
            worker.stop()

    def start_all(self) -> None:
        with session() as s:
            cameras = s.exec(select(Camera).where(Camera.enabled == True)).all()  # noqa: E712
        for cam in cameras:
            self.start(cam)

    def stop_all(self) -> None:
        for cam_id in list(self.workers):
            self.stop(cam_id)

    def resume(self) -> int:
        """Start every enabled camera that is not already running. Returns how many were started."""
        with session() as s:
            cameras = s.exec(select(Camera).where(Camera.enabled == True)).all()  # noqa: E712
        started = 0
        for cam in cameras:
            if cam.id not in self.workers:
                self.start(cam)
                started += 1
        return started

    def get(self, camera_id: int) -> CameraWorker | None:
        return self.workers.get(camera_id)

    def reload_rules(self, camera_id: int) -> None:
        worker = self.workers.get(camera_id)
        if worker:
            worker.reload_rules()

    def status(self) -> dict[int, dict]:
        return {cid: dict(w.status) for cid, w in self.workers.items()}


manager = PipelineManager()
