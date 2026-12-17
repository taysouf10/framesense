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
from .db import Alert, Camera, Rule, session
from .incidents import Incidents, is_walking
from .tuning import get_tuning
from .hub import hub
from .rules.engine import ActiveRule, Candidate, Observation, PersonObs, RuleEngine
from .rules.presets import apply_current_tuning, preset_name
from .rules.schema import RuleDef, VlmStep
from .remote_detect import RemoteDetection, RemoteDetectionError, service_url
from .vision import (Detector, Person, annotate, assign_zones, zone_difference,
                     zone_occluded, zone_rect, zone_reference)

log = logging.getLogger("framesense.pipeline")
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
def fmt_clock(seconds: float) -> str:
    return f"{int(seconds // 60)}:{int(seconds % 60):02d}"


ai_pool = ThreadPoolExecutor(max_workers=max(settings.ai_parallel, 1), thread_name_prefix="ai")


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
        self.ring: deque[tuple[float, bytes, dict[int, tuple], tuple[bytes, float] | None]] = deque()
        self.refs: dict[str, np.ndarray] = {}
        self.diff_zones: set[str] = set()
        self.need_pose = False
        self.person_crops = False
        self._frame_size = (0, 0)
        self._annotated: np.ndarray | None = None
        self._annotated_t = -1.0
        self._ai_backoff_until = 0.0
        # An uploaded video is scanned from end to end as fast as possible; a camera is followed live.
        self.scan = camera.kind == "file"
        self._ai_lock = threading.Lock()
        self._ai_slots = threading.Semaphore(max(settings.ai_parallel, 1) * 2)   # scan: clips waiting for the model
        self.ai_pending = 0
        self.ai_done = 0
        self.ai_alerts = 0
        self.ai_unreadable = 0
        self.incidents = Incidents()
        self.tuning = get_tuning()           # cost settings, read once per run
        self.ai_saved = 0                    # clips not sent: person already flagged, or only walking past
        self.walk_clips = 0                  # clips showing someone who only walks through the picture
        self.tokens_in = 0
        self.tokens_out = 0
        self.detect_stats: dict = {}
        self.checks: list[list] = []         # [time in the video, 0 nothing | 1 alert | 2 unreadable answer]
        self._ai_failed: str | None = None
        self._last_live_encode = 0.0
        self.zone_diff: dict[str, float | None] = {}
        self._last_diff_t = float("-inf")
        self._last_stats = 0.0
        self._fps = 0.0
        self._last_wall = None
        self.status: dict = {"camera_id": self.cam_id, "state": "starting", "fps": 0.0,
                             "persons": 0, "zones": {}, "t": 0.0, "detail": "", "scan": self.scan,
                             "progress": None, "speed": None, "ai_pending": 0, "ai_done": 0, "ai_skipped": 0,
                             "ai_alerts": 0, "detector": None, "detect_progress": None, "summary": None}
        self.reload_rules()
        self.load_refs()

    # ------------------------------------------------------------ configuration

    def reload_rules(self) -> None:
        with session() as s:
            rows = s.exec(select(Rule).where(Rule.camera_id == self.cam_id, Rule.enabled == True)).all()  # noqa: E712
        active = []
        for r in rows:
            try:
                definition = apply_current_tuning(r.use_case, RuleDef.model_validate(r.definition),
                                                  mode="scan" if self.scan else "live", parallel=settings.ai_parallel)
                active.append(ActiveRule(r.id, preset_name(r.use_case, r.name), r.use_case, definition))
            except Exception as e:
                log.warning("rule %s ignored: %s", r.id, e)
        self.engine.set_rules(active)
        self.diff_zones = {c.zone for r in active for c in r.definition.conditions
                           if c.metric == "zone_diff" and c.zone}
        self.need_pose = any(c.metric == "fallen_count" for r in active for c in r.definition.conditions)
        self.person_crops = any(r.definition.vlm and r.definition.vlm.scope == "person" for r in active)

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
        self.detector = None
        if not self.scan:                # a scan picks its detector later: the GPU service, or this machine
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
                if self.scan:       # starting the scan over by itself would repeat the alerts already raised
                    self._set_state("error", f"Scan stopped by an error: {e}")
                    self._mark_finished()
                    return
                self._set_state("reconnecting", f"Error: {e}")
                finished = False
                self.stop_event.wait(2)
            finally:
                cap.release()
            if finished:
                self._set_state("error" if self._ai_failed else "finished", self.status.get("detail") or "End of the video")
                self._mark_finished()
                return
            if not self.stop_event.is_set() and self.kind != "file":
                self._set_state("reconnecting", "Stream interrupted, reconnecting…")
        self._set_state("stopped", "")

    def _run_file(self, cap: cv2.VideoCapture) -> bool:
        """Uploaded video: scanned from its first to its last frame, as fast as the machines allow.

        People are found on every frame by the GPU detection service when there is one (the scan
        here then only replays the file with those results), otherwise on this machine. Nothing is
        paced to real time and nothing is dropped: when the AI model is slower than the scan, the
        scan waits for it. Returns True when the scan is over.
        """
        src_fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        if not 1 <= src_fps <= 120:
            src_fps = 25.0
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        needs_ai = self._needs_ai()
        if needs_ai and ai_gateway.ai_configured() and ai_gateway.engine_status()["state"] != "ready":
            try:
                ai_gateway.wake()            # starts now, so the model loads while people are being found
            except ai_gateway.AIError:
                pass
        remote = self._remote_detection(src_fps)
        if needs_ai and not self._wait_for_ai():      # an on-demand GPU is started and tested first
            if remote:
                remote.cancel()
            if self.stop_event.is_set():
                return False
            self.status["detail"] = f"Scan not started: {self._ai_failed}"
            log.info("camera %s: %s", self.cam_id, self.status["detail"])
            return True
        self._set_state("running", "")
        started = time.monotonic()
        index = 0
        try:
            if remote:
                index = self._scan_with_gpu(cap, remote, src_fps, total, started)
            else:
                index = self._scan_here(cap, src_fps, total, started)
        finally:
            if remote:
                remote.cancel()
        if self.stop_event.is_set():
            return False
        if not self._ai_failed:
            for c in self.engine.flush():            # whoever is still in view at the last frame
                self._on_candidate(c, self._snapshot_at(c.t))
            self._set_state("finishing", "Waiting for the last AI checks")
            while self.ai_pending > 0 and not self.stop_event.is_set() and not self._ai_failed:
                self.stop_event.wait(0.2)
                self._publish_stats()
        if self.stop_event.is_set():
            return False
        took = time.monotonic() - started
        if self._ai_failed:
            self.status["detail"] = f"Scan stopped at {fmt_clock(index / src_fps)} of the video: {self._ai_failed}."
        else:
            where = (("every frame" if remote.step == 1 else f"{src_fps / remote.step:.0f} frames per second")
                     + " checked for people on the GPU") if remote else (
                "every frame checked for people" if settings.scan_fps <= 0 else
                f"checked for people {settings.scan_fps:g} times per second of video")
            self.status.update(progress=1.0, detail=(
                f"Scan complete in {took:.0f} s: {fmt_clock(index / src_fps)} of video, {where}, "
                f"{self.ai_done} AI check{'' if self.ai_done == 1 else 's'}"
                f"{f' ({self.ai_unreadable} with an unreadable answer)' if self.ai_unreadable else ''}, "
                f"{self.incidents.positives} flagged, grouped into "
                f"{self.ai_alerts} alert{'' if self.ai_alerts == 1 else 's'}"))
        for inc in self.incidents.items:             # final counts, for answers that came in before their alert existed
            self._save_incident(inc)
        hub.publish({"type": "changed", "scope": "alerts"})
        gpu_cost = took * (settings.price_model_gpu_s + (settings.price_detect_gpu_s if remote else 0))
        api_cost = (self.tokens_in * settings.price_api_in_per_m + self.tokens_out * settings.price_api_out_per_m) / 1e6
        self.status.update(summary={"took_s": round(took), "video_s": round(index / src_fps), "frames": index,
                                    "frames_looked": index // (remote.step if remote else 1),
                                    "detect": self.detect_stats, "saved": self.ai_saved,
                                    "tokens_in": self.tokens_in, "tokens_out": self.tokens_out,
                                    "gpu_cost": round(gpu_cost, 4), "api_cost": round(api_cost, 4),
                                    # after the scan the model's GPU stays awake its idle time, the detector's 2 minutes
                                    "idle_cost": round(settings.vlm_idle_min * 60 * settings.price_model_gpu_s
                                                       + (120 * settings.price_detect_gpu_s if remote else 0), 2),
                                    "walkers": {"on": self.tuning["skip_walkers"], "clips": self.walk_clips,
                                                "alerts_lost": sum(1 for i in self.incidents.items if not i["still"])},
                                    "positives": self.incidents.positives,
                                    "detector": "gpu" if remote else "local", "ai_checks": self.ai_done,
                                    "alerts": self.ai_alerts, "unreadable": self.ai_unreadable})
        log.info("camera %s: %s", self.cam_id, self.status["detail"])
        return True

    def _remote_detection(self, src_fps: float) -> RemoteDetection | None:
        """The GPU detection service for this scan, started, or None to detect on this machine."""
        if not settings.remote_detect:
            return None
        cfg = ai_gateway.ai_config()
        url = service_url(cfg["base_url"])
        if not url:
            return None
        fps = self.tuning["detect_fps"]
        remote = RemoteDetection(url, cfg.get("api_key") or "", self.source, settings.live_width,
                                 self.need_pose, self.stop_event,
                                 step=max(1, round(src_fps / fps)) if fps else 1)
        self._set_state("waking", "Starting the GPU that finds people")
        if not remote.available():
            self.status["detector"] = "local"
            return None
        remote.start()
        self.status["detector"] = "gpu"
        return remote

    def _scan_with_gpu(self, cap: cv2.VideoCapture, remote: RemoteDetection, src_fps: float, total: int,
                       started: float) -> int:
        """Replay the file with the people the GPU found on each frame. Returns the frames read.

        Every frame goes through the rules; only some are turned into pictures (for the model, the
        extracts and the view on screen), which is what lets this run much faster than the video.
        """
        step = remote.step                   # the GPU looked at one frame in `step`
        looked_fps = src_fps / step
        keep_every = max(1, round(looked_fps / settings.store_fps)) if settings.store_fps > 0 else 1
        index = 0
        while not self.stop_event.is_set() and not self._ai_failed:
            if index % step:                 # a frame the GPU did not look at: nothing to do with it
                if not cap.grab():
                    break
                index += 1
                continue
            try:
                people = remote.people(index + 1)
            except RemoteDetectionError as e:
                if not self.stop_event.is_set():
                    self._ai_failed = str(e)
                break
            if (index // step) % keep_every == 0:
                ok, frame = cap.read()
            else:
                ok, frame = cap.grab(), None
            if not ok:
                break
            index += 1
            t = index / src_fps
            elapsed = time.monotonic() - started
            self.status.update(progress=round(min(index / total, 1.0), 3) if total else None,
                               speed=round(t / elapsed, 1) if elapsed > 1 else None,
                               detect_progress=remote.progress())
            self._process(frame, t, people)
        if remote.elapsed_s:
            self.detect_stats = {"frames": remote.covered // step, "seconds": remote.elapsed_s,
                                 "fps": round(remote.covered / step / remote.elapsed_s)}
            log.info("camera %s: GPU looked for people on %s frames in %.1f s (%s frames/s)", self.cam_id,
                     self.detect_stats["frames"], remote.elapsed_s, self.detect_stats["fps"])
        return index

    def _scan_here(self, cap: cv2.VideoCapture, src_fps: float, total: int, started: float) -> int:
        """Detect people on this machine (its GPU if it has one). Returns the frames read."""
        step = 1 if settings.scan_fps <= 0 else max(1, round(src_fps / settings.scan_fps))
        self.detector = Detector(track_fps=src_fps / step)
        index = 0
        while not self.stop_event.is_set() and not self._ai_failed:
            for _ in range(step - 1):
                cap.grab()
            ok, frame = cap.read()
            if not ok:
                break
            index += step
            t = index / src_fps
            elapsed = time.monotonic() - started
            self.status.update(progress=round(min(index / total, 1.0), 3) if total else None,
                               speed=round(t / elapsed, 1) if elapsed > 1 else None)
            self._process(frame, t)
        return index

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

    def _process(self, frame: np.ndarray | None, t: float, people: list[Person] | None = None) -> None:
        """One moment of the source.

        `people` given: they were found elsewhere (GPU service). `frame` None: this moment is only
        run through the rules, no picture of it is kept.
        """
        original = frame
        if frame is not None:
            frame = fit_frame(frame)
            self._frame_size = (frame.shape[1], frame.shape[0])
        w, h = self._frame_size
        zones = self.zones
        if people is None:
            people = self.detector.detect(frame, with_pose=self.need_pose)
        assign_zones(people, zones, w, h)
        counts = {z["name"]: sum(1 for p in people if z["name"] in p.zones) for z in zones}

        if frame is not None and self.diff_zones and t - self._last_diff_t >= 1.0:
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

        now = time.monotonic()
        if frame is not None:
            ok, raw = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 80])
            # People are detected on a reduced frame, but the model is shown each person cut out of the
            # frame at its original size (up to 1920 wide) when the source is larger: more real detail.
            sharp = None
            if self.person_crops and people and original.shape[1] > w * 1.1:
                if original.shape[1] > 1920:
                    original = cv2.resize(original, (1920, round(original.shape[0] * 1920 / original.shape[1])),
                                          interpolation=cv2.INTER_AREA)
                ok, big = cv2.imencode(".jpg", original, [cv2.IMWRITE_JPEG_QUALITY, 88])
                sharp = (big.tobytes(), original.shape[1] / w)
            self.ring.append((t, raw.tobytes(), {p.tid: p.box for p in people}, sharp))
            while self.ring and t - self.ring[0][0] > settings.clip_seconds:
                self.ring.popleft()
            if not self.scan or candidates or now - self._last_live_encode >= 0.08 or self.latest_jpeg is None:
                # a scan runs faster than anyone can watch: the view is refreshed about 12 times a second
                self._annotated, self._annotated_t = annotate(frame, people, zones, counts), t
                self._last_live_encode = now
                ok, live = cv2.imencode(".jpg", self._annotated, [cv2.IMWRITE_JPEG_QUALITY, 75])
                self.latest_jpeg = live.tobytes()
                self.frame_seq += 1
            self.latest_frame = frame

        for c in candidates:
            # illustrated by the current picture when there is one, otherwise by the closest one kept
            recent = self._annotated is not None and abs(self._annotated_t - c.t) <= 0.3
            self._on_candidate(c, self._annotated if recent else self._snapshot_at(c.t))

        if self._last_wall is not None:
            self._fps = 0.9 * self._fps + 0.1 / max(now - self._last_wall, 1e-3)
        self._last_wall = now
        self.status.update(fps=round(self._fps, 1), persons=len(people), zones=counts, t=round(t, 1),
                           zone_diff={k: (None if v is None else round(v, 2)) for k, v in self.zone_diff.items()})
        if now - self._last_stats >= 1.0:
            self._publish_stats()

    def _needs_ai(self) -> bool:
        return any(r.definition.vlm and r.definition.vlm.required for r in self.engine.rules)

    def _wait_for_ai(self) -> bool:
        """Scan only: make sure the model server is awake and has passed its test. Blocks meanwhile."""
        if ai_gateway.engine_status()["state"] == "ready":
            return True
        previous = self.status.get("state")
        self._set_state("waking", "Waking the GPU and testing it before the scan goes on")
        ready, reason = ai_gateway.ensure_ready(self.stop_event)
        if self.stop_event.is_set():
            return False
        if not ready:
            self._ai_failed = reason
            return False
        self._set_state(previous if previous in ("running", "finishing") else "running", "")
        return True

    def _publish_stats(self) -> None:
        self._last_stats = time.monotonic()
        self.status.update(ai_pending=self.ai_pending, ai_done=self.ai_done, ai_skipped=self.engine.skipped(),
                           ai_alerts=self.ai_alerts)
        hub.publish({"type": "stats", **self.status})

    def _snapshot_at(self, t: float) -> np.ndarray:
        """The frame closest to time t among the last seconds kept in memory."""
        entries = list(self.ring)
        if not entries:
            return self.latest_frame
        entry = min(entries, key=lambda e: abs(e[0] - t))
        return cv2.imdecode(np.frombuffer(entry[1], np.uint8), cv2.IMREAD_COLOR)

    # ------------------------------------------------------------ events

    def _clip(self) -> tuple[list[bytes], float]:
        entries = list(self.ring)
        span = entries[-1][0] - entries[0][0] if len(entries) > 1 else 0
        return [e[1] for e in entries], (len(entries) - 1) / span if span > 0 else settings.analysis_fps

    def _on_candidate(self, c: Candidate, snapshot: np.ndarray) -> None:
        d = c.rule.definition
        frames, fps = self._clip()
        details = {"metrics": c.metrics, "held_s": c.held_s, "subject": c.subject}
        box = self._box_at(c.subject, c.t)
        walking = self._walking(c)
        if walking:
            self.walk_clips += 1

        def fire(ai):
            self.ai_alerts += 1 if c.needs_vlm else 0
            return events.create_alert(
                rule=c.rule, camera_id=self.cam_id, video_time=c.t, snapshot=snapshot,
                clip_frames=frames, clip_fps=fps, details=details, ai=ai)

        if not c.needs_vlm:
            fire(None)
            return
        ai_ok = ai_gateway.ai_configured()
        if ai_ok and self.scan:
            # a long stretch without anyone lets an on-demand GPU fall asleep: wake it and wait
            if self._ai_failed or not self._wait_for_ai():
                self.engine.vlm_result(c.rule.id, False, c.t, c.subject)
                return
        elif ai_ok and ai_gateway.engine_status()["state"] != "ready":
            # live camera: start waking the engine and let this check go, the stream does not wait
            try:
                ai_gateway.wake()
            except ai_gateway.AIError:
                pass
            ai_ok = False
        if ai_ok and walking and self.tuning["skip_walkers"]:
            # cost setting: someone who only walks through the picture is not shown to the model
            self.ai_saved += 1
            self.engine.vlm_result(c.rule.id, False, c.t, c.subject)
            return
        if ai_ok and time.monotonic() >= self._ai_backoff_until:
            images = self._vlm_images(d.vlm, c.subject, c.t if c.window_s else None, c.window_s)
            if self.scan:
                # a scan never drops a clip: it waits here until the model has room for it
                while not self._ai_slots.acquire(timeout=0.2):
                    self._publish_stats()
                    if self.stop_event.is_set() or self._ai_failed:
                        self.engine.vlm_result(c.rule.id, False, c.t, c.subject)
                        return
            with self._ai_lock:
                self.ai_pending += 1
            ai_pool.submit(self._vlm_job, c, images, fire, box, walking)
        elif d.vlm.required:
            self.engine.vlm_result(c.rule.id, False, c.t, c.subject)
            if self.scan:      # a scan that cannot ask the model would report "nothing found" wrongly
                self._ai_failed = self._ai_failed or "no AI engine is configured (see the GPU page)"
            elif not ai_gateway.accepting():
                self.status["detail"] = "Waking the GPU: AI checks start as soon as it is ready"
            else:
                self.status["detail"] = f'Rule "{c.rule.name}" is waiting: AI engine unavailable'
        else:
            self.engine.vlm_result(c.rule.id, True, c.t, c.subject)
            fire({"skipped": True, "explanation": "AI engine unavailable: alert not confirmed by the AI"})

    def _walking(self, c: Candidate) -> bool:
        """Does this clip show someone who only passes through? (see incidents.is_walking)"""
        if c.subject is None or not c.window_s:
            return False
        return is_walking([e[2][c.subject] for e in list(self.ring)
                           if c.t - c.window_s <= e[0] <= c.t + 1e-6 and c.subject in e[2]])

    def _box_at(self, subject: int | None, t: float) -> tuple | None:
        """Where the person was on screen around time t, from the pictures kept."""
        if subject is None:
            return None
        seen = [(abs(e[0] - t), e[2][subject]) for e in list(self.ring) if subject in e[2]]
        return min(seen, key=lambda item: item[0])[1] if seen else None

    def _save_incident(self, inc: dict) -> None:
        """Write on the alert how many clips flagged the same act, and over which stretch of video."""
        if not inc["alert_id"] or inc["clips"] < 2:
            return
        with session() as s:
            row = s.get(Alert, inc["alert_id"])
            if row:
                row.details = {**(row.details or {}), "clips": inc["clips"],
                               "t_from": round(max(inc["start"], 0.0), 1), "t_to": round(inc["end"], 1)}
                s.add(row)
                s.commit()

    def _vlm_job(self, c: Candidate, images: list[np.ndarray], fire, box: tuple | None = None,
                 walking: bool = False) -> None:
        examined = True
        try:
            if self.engine.is_flagged(c.rule.id, c.subject):
                # an earlier clip of this person raised the alert while this one was waiting:
                # the answer could only repeat it, so the model is not asked
                examined = False
                self.engine.vlm_result(c.rule.id, False, c.t, c.subject)
            else:
                self._vlm_check(c, images, fire, box, walking)
        except Exception:
            log.exception("AI check crashed")
            self.engine.vlm_result(c.rule.id, False, c.t, c.subject)
        finally:
            with self._ai_lock:
                self.ai_pending -= 1
                self.ai_done += 1 if examined else 0
                self.ai_saved += 0 if examined else 1
            if self.scan:
                self._ai_slots.release()

    def _analyze(self, v: VlmStep, images: list[np.ndarray]) -> dict:
        """One question to the model, asked a second time when the first attempt cannot be used."""
        try:
            return ai_gateway.analyze(v.prompt, images)
        except ai_gateway.AIAnswerError as first:
            log.warning("unusable answer from the model, asking again: %s", first)
            return ai_gateway.analyze(v.prompt, images)
        except ai_gateway.AIError as first:
            if not self.scan or self.stop_event.is_set():
                raise
            # the GPU may have been restarted under us: wake it again and ask once more, so a
            # long scan is not lost to one interruption
            log.warning("AI request failed, waking the engine and retrying once: %s", first)
            ai_gateway.invalidate()
            ready, _ = ai_gateway.ensure_ready(self.stop_event)
            if not ready:
                raise
            return ai_gateway.analyze(v.prompt, images)

    def _vlm_check(self, c: Candidate, images: list[np.ndarray], fire, box: tuple | None = None,
                   walking: bool = False) -> None:
        v = c.rule.definition.vlm
        try:
            result = self._analyze(v, images)
        except ai_gateway.AIAnswerError as e:
            # the model is there but answered nonsense twice for this clip: note it and go on
            log.warning("AI check %s cam=%s t=%.1f person=%s -> unreadable answer: %s",
                        c.rule.use_case, self.cam_id, c.t, c.subject, e)
            self.ai_unreadable += 1
            self.checks.append([round(c.t, 1), 2])
            self.engine.vlm_result(c.rule.id, False, c.t, c.subject)
            hub.publish({"type": "ai_check", "camera_id": self.cam_id, "rule": c.rule.name,
                         "use_case": c.rule.use_case, "error": str(e)})
            return
        except ai_gateway.AIError as e:
            self.engine.vlm_result(c.rule.id, not v.required, c.t, c.subject)
            hub.publish({"type": "ai_check", "camera_id": self.cam_id, "rule": c.rule.name,
                         "use_case": c.rule.use_case, "error": str(e)})
            if self.scan:
                # skipping part of a video silently would defeat the scan: stop and say why
                log.warning("AI analysis failed, scan stopped: %s", e)
                self._ai_failed = f"the AI engine does not answer ({e})"
                return
            log.warning("AI analysis failed (pausing AI requests for 30 s): %s", e)
            self._ai_backoff_until = time.monotonic() + 30   # do not hammer an engine that is rejecting us
            if not v.required:
                fire({"error": str(e), "explanation": "AI analysis failed: alert not confirmed by the AI"})
            return
        self.status["detail"] = ""
        with self._ai_lock:
            self.tokens_in += result.get("tokens_in", 0)
            self.tokens_out += result.get("tokens_out", 0)
        positive = result["detected"] and result["confidence"] >= v.min_confidence
        log.info("AI check %s cam=%s t=%.1f person=%s -> %s (detected=%s conf=%.2f, %s img, %.1fs) %s",
                 c.rule.use_case, self.cam_id, c.t, c.subject, "ALERT" if positive else "nothing",
                 result["detected"], result["confidence"], result["images"], result["latency_s"],
                 result["explanation"][:160])
        self.engine.vlm_result(c.rule.id, positive, c.t, c.subject)
        if len(self.checks) < 5000:
            self.checks.append([round(c.t, 1), 1 if positive else 0])
        hub.publish({"type": "ai_check", "camera_id": self.cam_id, "rule": c.rule.name,
                     "use_case": c.rule.use_case, "positive": positive, "video_time": round(c.t, 1), **result})
        if not positive:
            return
        # one act is usually flagged by several clips: only the first raises an alert, the others join it
        inc, new = self.incidents.add(c.t, c.window_s or v.span_s, c.subject, box, walking,
                                      key=c.rule.id, quiet_s=c.rule.definition.cooldown_s)
        if new:
            inc["alert_id"] = fire(result).id
        self._save_incident(inc)

    def _vlm_images(self, v: VlmStep, subject: int | None, t_end: float | None = None,
                    window_s: float | None = None) -> list[np.ndarray]:
        """The images sent to the model: `v.frames` moments spread over the window that ends at t_end.

        For a person they are all cut to one steady rectangle around that person, taken only from
        the frames in which the tracker saw them.
        """
        entries = list(self.ring)
        if not entries:
            return []
        if t_end is None:
            t_end = entries[-1][0]
        span = max(window_s if window_s is not None else v.span_s, 0.01)
        window = [e for e in entries if t_end - span <= e[0] <= t_end + 1e-6]
        if v.scope == "person" and subject is not None:
            window = [e for e in window if subject in e[2]] or window
        window = window or entries[-1:]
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
            if v.scope == "person" and all(e[3] for e in picked):
                # same rectangle, cut out of the frames kept at their original size
                images = []
                for e in picked:
                    big, k = cv2.imdecode(np.frombuffer(e[3][0], np.uint8), cv2.IMREAD_COLOR), e[3][1]
                    images.append(big[int(rect[1] * k):int(rect[3] * k), int(rect[0] * k):int(rect[2] * k)])
            else:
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

    def scanning(self) -> bool:
        """True while an uploaded video is being scanned (including the wait for its last AI checks)."""
        return any(w.scan and w.is_alive() for w in list(self.workers.values()))

    def reload_rules(self, camera_id: int) -> None:
        worker = self.workers.get(camera_id)
        if worker:
            worker.reload_rules()

    def status(self) -> dict[int, dict]:
        return {cid: dict(w.status) for cid, w in self.workers.items()}


manager = PipelineManager()
