"""Computer vision: person detection, tracking, posture and zones of interest."""
from __future__ import annotations

import math
import threading
from dataclasses import dataclass, field

import cv2
import numpy as np

from .config import settings

# COCO keypoint indices used by YOLO pose models
L_SHOULDER, R_SHOULDER, L_HIP, R_HIP = 5, 6, 11, 12
_load_lock = threading.Lock()


@dataclass
class Person:
    tid: int
    box: tuple[float, float, float, float]      # x1, y1, x2, y2 in pixels
    conf: float
    keypoints: np.ndarray | None = None         # (17, 3): x, y, confidence
    fallen: bool = False
    zones: set[str] = field(default_factory=set)


def resolve_device() -> str:
    if settings.device != "auto":
        return settings.device
    try:
        import torch

        if torch.cuda.is_available():
            return "cuda"
        if torch.backends.mps.is_available():    # Apple Silicon GPU
            return "mps"
    except Exception:
        pass
    return "cpu"


def is_fallen(box: tuple[float, float, float, float], kpts: np.ndarray | None) -> bool:
    """Posture heuristic: torso close to horizontal, or a very wide box.

    Deliberately simple. The rule engine adds a minimum duration and the
    multimodal model can confirm, which removes most bending/crouching cases.
    """
    x1, y1, x2, y2 = box
    w, h = max(x2 - x1, 1.0), max(y2 - y1, 1.0)
    aspect = w / h
    if kpts is not None and min(kpts[i, 2] for i in (L_SHOULDER, R_SHOULDER, L_HIP, R_HIP)) > 0.4:
        sx, sy = (kpts[L_SHOULDER, :2] + kpts[R_SHOULDER, :2]) / 2
        hx, hy = (kpts[L_HIP, :2] + kpts[R_HIP, :2]) / 2
        angle = math.degrees(math.atan2(abs(sx - hx), abs(sy - hy) + 1e-6))  # 0 = upright
        return angle > 55 and aspect > 1.0
    return aspect > 1.5


def _iou(a, b) -> float:
    x1, y1, x2, y2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(x2 - x1, 0.0) * max(y2 - y1, 0.0)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


class Detector:
    """Person detector + ByteTrack. One instance per camera (tracker state is per stream).

    Every detection is reported. A person the tracker has not confirmed yet gets a
    temporary negative id: it counts in zones immediately, but has no dwell time.
    """

    def __init__(self, track_fps: float | None = None) -> None:
        """`track_fps`: frames per second fed to the tracker, when it is known (a video scanned
        frame by frame). A lost person is then remembered for about 3 seconds of video."""
        from ultralytics import YOLO
        from ultralytics import settings as yolo_settings

        with _load_lock:  # first use may download the weights
            if yolo_settings.get("sync", True):
                yolo_settings.update({"sync": False})   # no usage telemetry sent out
            self.model = YOLO(settings.yolo_model)
            self.pose = None
        self.device = resolve_device()
        self.track_buffer = 30 if not track_fps else max(30, round(3 * track_fps))
        self.tracker = self._new_tracker()

    def _new_tracker(self):
        from ultralytics.trackers.byte_tracker import BYTETracker
        from ultralytics.utils import IterableSimpleNamespace

        args = IterableSimpleNamespace(
            tracker_type="bytetrack", track_high_thresh=0.25, track_low_thresh=0.1,
            new_track_thresh=0.25, track_buffer=self.track_buffer, match_thresh=0.8, fuse_score=True)
        try:
            return BYTETracker(args=args)
        except TypeError:                     # older library versions
            return BYTETracker(args=args, frame_rate=30)

    def reset(self) -> None:
        """Forget tracks (new video, loop restart)."""
        self.tracker = self._new_tracker()

    def _predict(self, model, frame, device: str | None = None):
        return model.predict(frame, classes=[0], conf=settings.detect_conf, imgsz=settings.detect_imgsz,
                             device=device or self.device, verbose=False)[0]

    def _pose_keypoints(self, frame: np.ndarray, boxes: np.ndarray) -> list[np.ndarray | None]:
        """Run the pose model and attach its keypoints to the detector's boxes by overlap."""
        if self.pose is None:
            from ultralytics import YOLO

            with _load_lock:
                self.pose = YOLO(settings.pose_model)
        # pose models are unreliable on the Apple GPU: that small model runs on the CPU there
        r = self._predict(self.pose, frame, "cpu" if self.device == "mps" else None)
        if r.keypoints is None or len(r.boxes) == 0:
            return [None] * len(boxes)
        pose_boxes, kpts = r.boxes.xyxy.cpu().numpy(), r.keypoints.data.cpu().numpy()
        out = []
        for box in boxes:
            ious = [_iou(box, pb) for pb in pose_boxes]
            best = int(np.argmax(ious))
            out.append(kpts[best] if ious[best] > 0.5 else None)
        return out

    def detect(self, frame: np.ndarray, with_pose: bool = False) -> list[Person]:
        return self._people(self._predict(self.model, frame), frame, with_pose)

    def detect_batch(self, frames: list[np.ndarray], with_pose: bool = False) -> list[list[Person]]:
        """Consecutive frames of one video, detected together (fast on a GPU), tracked in order."""
        if not frames:
            return []
        results = self.model.predict(frames, classes=[0], conf=settings.detect_conf, imgsz=settings.detect_imgsz,
                                     device=self.device, half=str(self.device).startswith("cuda"), verbose=False)
        return [self._people(r, f, with_pose) for r, f in zip(results, frames)]

    def _people(self, result, frame: np.ndarray, with_pose: bool) -> list[Person]:
        boxes = result.boxes.cpu().numpy()
        if len(boxes) == 0:
            return []
        tracks = self.tracker.update(boxes, frame)   # rows: x1, y1, x2, y2, track id, score, class, detection index
        ids = {int(t[-1]): int(t[4]) for t in tracks}
        xyxy = boxes.xyxy
        if result.keypoints is not None:             # the main model is itself a pose model
            kpts = list(result.keypoints.data.cpu().numpy())
        elif with_pose:
            kpts = self._pose_keypoints(frame, xyxy)
        else:
            kpts = [None] * len(boxes)
        people = []
        for i in range(len(boxes)):
            box = tuple(float(v) for v in xyxy[i])
            people.append(Person(tid=ids.get(i, -(i + 1)), box=box, conf=float(boxes.conf[i]),
                                 keypoints=kpts[i], fallen=is_fallen(box, kpts[i])))
        return people


# ---------------------------------------------------------------- zones

def zone_polygon(zone: dict, width: int, height: int) -> np.ndarray:
    pts = np.array(zone.get("points", []), dtype=np.float32).reshape(-1, 2)
    return (pts * np.array([width, height], dtype=np.float32)).astype(np.int32)


def assign_zones(people: list[Person], zones: list[dict], width: int, height: int) -> None:
    """Tag each person with the zones that contain their anchor point."""
    polys = [(z, zone_polygon(z, width, height)) for z in zones if len(z.get("points", [])) >= 3]
    for p in people:
        x1, y1, x2, y2 = p.box
        feet = ((x1 + x2) / 2, y2)
        center = ((x1 + x2) / 2, (y1 + y2) / 2)
        p.zones = set()
        for z, poly in polys:
            pt = center if z.get("anchor") == "center" else feet
            if cv2.pointPolygonTest(poly, (float(pt[0]), float(pt[1])), False) >= 0:
                p.zones.add(z["name"])


def zone_rect(zone: dict, width: int, height: int, margin: float = 0.0) -> tuple[int, int, int, int]:
    poly = zone_polygon(zone, width, height)
    x, y, w, h = cv2.boundingRect(poly)
    mx, my = int(w * margin), int(h * margin)
    return max(x - mx, 0), max(y - my, 0), min(x + w + mx, width), min(y + h + my, height)


def _zone_gray(frame: np.ndarray, zone: dict) -> tuple[np.ndarray, np.ndarray]:
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = zone_rect(zone, w, h)
    crop = cv2.cvtColor(frame[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
    crop = cv2.GaussianBlur(cv2.resize(crop, (160, 160)), (5, 5), 0)
    mask = np.zeros((y2 - y1, x2 - x1), dtype=np.uint8)
    cv2.fillPoly(mask, [zone_polygon(zone, w, h) - np.array([x1, y1])], 255)
    return crop, cv2.resize(mask, (160, 160), interpolation=cv2.INTER_NEAREST)


def zone_reference(frame: np.ndarray, zone: dict) -> np.ndarray:
    """Grayscale thumbnail of the zone, stored as the 'normal state' reference."""
    return _zone_gray(frame, zone)[0]


def zone_difference(frame: np.ndarray, zone: dict, reference: np.ndarray) -> float:
    """Share (0..1) of the zone whose appearance differs from the reference."""
    crop, mask = _zone_gray(frame, zone)
    # normalise global brightness so a lighting change alone does not trigger
    crop = cv2.convertScaleAbs(crop, alpha=1.0, beta=float(reference.mean() - crop.mean()))
    changed = (cv2.absdiff(crop, reference) > 35) & (mask > 0)
    total = int((mask > 0).sum())
    return float(changed.sum()) / total if total else 0.0


def zone_occluded(people: list[Person], zone: dict, width: int, height: int) -> bool:
    """True when a person's box overlaps the zone (someone standing in front of the shelf)."""
    zx1, zy1, zx2, zy2 = zone_rect(zone, width, height)
    return any(p.box[0] < zx2 and p.box[2] > zx1 and p.box[1] < zy2 and p.box[3] > zy1 for p in people)


# ---------------------------------------------------------------- drawing

def annotate(frame: np.ndarray, people: list[Person], zones: list[dict], counts: dict[str, int]) -> np.ndarray:
    out = frame.copy()
    h, w = out.shape[:2]
    for z in zones:
        if len(z.get("points", [])) < 3:
            continue
        poly = zone_polygon(z, w, h)
        cv2.polylines(out, [poly], True, (255, 170, 0), 2, cv2.LINE_AA)
        label = f"{z['name']}: {counts.get(z['name'], 0)}"
        x, y = int(poly[:, 0].min()), int(poly[:, 1].min())
        cv2.putText(out, label, (x + 4, max(y + 18, 18)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 170, 0), 2, cv2.LINE_AA)
    for p in people:
        x1, y1, x2, y2 = (int(v) for v in p.box)
        color = (0, 0, 255) if p.fallen else (80, 200, 80)
        cv2.rectangle(out, (x1, y1), (x2, y2), color, 2)
        tag = (f"#{p.tid}" if p.tid >= 0 else "") + (" FALL?" if p.fallen else "")
        cv2.putText(out, tag, (x1, max(y1 - 6, 14)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2, cv2.LINE_AA)
    return out
