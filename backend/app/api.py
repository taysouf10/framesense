"""REST API: cameras, zones, rules, alerts, AI settings."""
from __future__ import annotations

import asyncio
import re
import shutil
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

import cv2
from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlmodel import select

from . import ai_gateway
from .config import APP_VERSION, settings
from .db import Alert, Camera, Rule, get_setting, session, set_setting, utcnow
from .hub import hub
from .pipeline import make_preview, manager, preview_path, probe_source, ref_path
from .rules.presets import PRESETS, build_preset, preset_name
from .rules.schema import METRICS_HELP, RuleDef, VlmStep, validate_rule
from .tuning import get_tuning, set_tuning

router = APIRouter(prefix="/api")


def _changed(scope: str) -> None:
    """Tell every open page (any device) that cameras, rules or alerts changed, so none shows stale data."""
    hub.publish({"type": "changed", "scope": scope})


def _get(model, item_id: int):
    with session() as s:
        row = s.get(model, item_id)
    if not row:
        raise HTTPException(404, "Not found")
    return row


def _still_frame(cam: Camera):
    """First frame of a recorded video (created on demand for videos uploaded before this existed)."""
    if cam.kind != "file":
        return None
    import cv2

    path = preview_path(cam.id)
    if path.exists():
        return cv2.imread(str(path))
    return make_preview(cam.id, cam.source)


def _camera_out(cam: Camera) -> dict:
    data = cam.model_dump(mode="json")
    # never send stream credentials back to the browser
    data["source"] = re.sub(r"//[^/@]+@", "//***@", cam.source) if cam.kind != "file" else cam.source.split("/")[-1]
    data["references"] = [z["name"] for z in cam.zones or [] if ref_path(cam.id, z["name"]).exists()]
    data["rules"] = _active_rules(cam.id)        # what a scan of this source will look for
    data["duration_s"] = _duration(cam)
    return data


def _delete_alerts(cam_id: int) -> int:
    """Remove the alerts of a source with their snapshots and extracts."""
    with session() as s:
        rows = s.exec(select(Alert).where(Alert.camera_id == cam_id)).all()
        for a in rows:
            for name in (a.snapshot, a.clip):
                if name:
                    (settings.media_dir / name).unlink(missing_ok=True)
            s.delete(a)
        s.commit()
    return len(rows)


_durations: dict[str, float] = {}


def _duration(cam: Camera) -> float | None:
    """Length of a recorded video in seconds."""
    if cam.kind != "file":
        return None
    if cam.source not in _durations:
        cap = cv2.VideoCapture(cam.source, cv2.CAP_FFMPEG)
        fps, frames = cap.get(cv2.CAP_PROP_FPS) or 0, cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
        cap.release()
        _durations[cam.source] = round(frames / fps, 1) if fps > 0 and frames > 0 else 0.0
    return _durations[cam.source] or None


def _active_rules(cam_id: int) -> list[dict]:
    with session() as s:
        rows = s.exec(select(Rule).where(Rule.camera_id == cam_id, Rule.enabled == True)).all()  # noqa: E712
    return [{"id": r.id, "use_case": r.use_case, "name": preset_name(r.use_case, r.name)} for r in rows]


# ---------------------------------------------------------------- status

@router.get("/status")
def status() -> dict:
    from .vision import resolve_device

    return {"version": APP_VERSION, "device": resolve_device(), "model": settings.yolo_model,
            "analysis_fps": settings.analysis_fps, "scan_fps": settings.scan_fps, "ai_parallel": settings.ai_parallel,
            "ai_configured": ai_gateway.ai_configured(), "cameras": manager.status()}


# ---------------------------------------------------------------- cameras

class CameraIn(BaseModel):
    name: str = Field(min_length=1)
    source: str = Field(min_length=4)
    enabled: bool = True


class CameraPatch(BaseModel):
    name: Optional[str] = None
    source: Optional[str] = None
    enabled: Optional[bool] = None
    loop: Optional[bool] = None


class Zone(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    anchor: str = "feet"
    points: list[tuple[float, float]] = Field(min_length=3)


@router.get("/cameras")
def list_cameras() -> list[dict]:
    with session() as s:
        return [_camera_out(c) for c in s.exec(select(Camera).order_by(Camera.id)).all()]


@router.post("/cameras/test")
async def test_camera(body: dict) -> dict:
    source = str(body.get("source", ""))
    if not re.match(r"^(rtsp|rtsps|http|https)://", source):
        raise HTTPException(400, "The address must start with rtsp://, rtsps://, http:// or https://")
    return await asyncio.to_thread(probe_source, source)


@router.post("/cameras")
def create_camera(body: CameraIn) -> dict:
    if not re.match(r"^(rtsp|rtsps|http|https)://", body.source):
        raise HTTPException(400, "The address must start with rtsp://, rtsps://, http:// or https://")
    cam = Camera(name=body.name, kind="rtsp", source=body.source, enabled=body.enabled)
    with session() as s:
        s.add(cam)
        s.commit()
        s.refresh(cam)
    if cam.enabled:
        manager.start(cam)
    _changed("cameras")
    return _camera_out(cam)


@router.post("/cameras/upload")
def upload_video(name: str = Form(...), file: UploadFile = File(...)) -> dict:
    ext = (file.filename or "").rsplit(".", 1)[-1].lower()
    if ext not in ("mp4", "mov", "avi", "mkv", "webm"):
        raise HTTPException(400, "Unsupported format (use mp4, mov, avi, mkv or webm)")
    path = settings.videos_dir / f"{int(time.time() * 1000)}.{ext}"
    with path.open("wb") as out:
        shutil.copyfileobj(file.file, out)
    if not probe_source(str(path))["ok"]:
        path.unlink(missing_ok=True)
        raise HTTPException(400, "This video cannot be read")
    # A recorded video waits for the user: zones and rules can be prepared on its first frame,
    # and the scan starts from the first frame when they press Start. It is scanned once.
    cam = Camera(name=name, kind="file", source=str(path), enabled=False, loop=False)
    with session() as s:
        s.add(cam)
        s.commit()
        s.refresh(cam)
    make_preview(cam.id, cam.source)
    _changed("cameras")
    return _camera_out(cam)


@router.post("/cameras/{cam_id}/start")
def start_camera(cam_id: int) -> dict:
    """Start the analysis, or start it again: a recorded video always begins at its first second."""
    with session() as s:
        cam = s.get(Camera, cam_id)
        if not cam:
            raise HTTPException(404, "Camera not found")
        if cam.kind == "file" and not _active_rules(cam_id):
            # scanning without a rule finds nothing and would report "0 alerts" as if all were well
            raise HTTPException(409, "No rule is active on this video, so a scan would detect nothing. "
                                     "Activate a use case first (Rules tab).")
        cam.enabled = True
        s.add(cam)
        s.commit()
        s.refresh(cam)
    if cam.kind == "file" and _delete_alerts(cam_id):
        _changed("alerts")           # a new scan replaces the results of the previous one
    manager.start(cam)
    _changed("cameras")
    return _camera_out(cam)


@router.get("/cameras/{cam_id}/timeline")
def camera_timeline(cam_id: int) -> dict:
    """Where in the video the model was asked about someone, and what it answered (last scan)."""
    with session() as s:
        cam = s.get(Camera, cam_id)
    if not cam:
        raise HTTPException(404, "Camera not found")
    worker = manager.get(cam_id)
    return {"duration_s": _duration(cam), "checks": list(worker.checks) if worker else []}


class QuickRuleIn(BaseModel):
    use_case: str = "VOL-01"


@router.post("/cameras/{cam_id}/quick-rule")
def quick_rule(cam_id: int, body: QuickRuleIn) -> dict:
    """One click instead of zone + rule: watch the whole image (or the only zone drawn) for a use case."""
    if body.use_case != "VOL-01":
        raise HTTPException(400, "Only shoplifting detection can be activated in one click")
    with session() as s:
        cam = s.get(Camera, cam_id)
        if not cam:
            raise HTTPException(404, "Camera not found")
        existing = s.exec(select(Rule).where(Rule.camera_id == cam_id, Rule.use_case == body.use_case)).first()
        if existing:
            existing.enabled = True
            s.add(existing)
            s.commit()
        else:
            zones = list(cam.zones or [])
            if len(zones) > 1:
                raise HTTPException(409, "This video has several zones: choose the one to watch in the Rules tab.")
            if not zones:
                # everyone on screen counts: a person is in the zone when the middle of their body is
                zones = [{"name": "Whole image", "anchor": "center",
                          "points": [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]]}]
                cam.zones = zones
                s.add(cam)
            definition = build_preset(body.use_case, {"shelf": zones[0]["name"]}, {})
            s.add(Rule(name=PRESETS[body.use_case]["name"], camera_id=cam_id, use_case=body.use_case,
                       enabled=True, definition=definition.model_dump()))
            s.commit()
        s.refresh(cam)
    worker = manager.get(cam_id)
    if worker:
        worker.set_zones(cam.zones or [])
    manager.reload_rules(cam_id)
    _changed("cameras")
    _changed("rules")
    return _camera_out(cam)


@router.post("/cameras/{cam_id}/stop")
def stop_camera(cam_id: int) -> dict:
    with session() as s:
        cam = s.get(Camera, cam_id)
        if not cam:
            raise HTTPException(404, "Camera not found")
        cam.enabled = False
        s.add(cam)
        s.commit()
        s.refresh(cam)
    manager.stop(cam_id)
    _changed("cameras")
    return _camera_out(cam)


@router.patch("/cameras/{cam_id}")
def update_camera(cam_id: int, body: CameraPatch) -> dict:
    with session() as s:
        cam = s.get(Camera, cam_id)
        if not cam:
            raise HTTPException(404, "Camera not found")
        for key, value in body.model_dump(exclude_none=True).items():
            if key == "source" and cam.kind == "file":
                continue
            setattr(cam, key, value)
        s.add(cam)
        s.commit()
        s.refresh(cam)
    manager.start(cam) if cam.enabled else manager.stop(cam.id)
    _changed("cameras")
    return _camera_out(cam)


@router.delete("/cameras/{cam_id}")
def delete_camera(cam_id: int) -> dict:
    manager.stop(cam_id)
    with session() as s:
        cam = s.get(Camera, cam_id)
        if not cam:
            raise HTTPException(404, "Camera not found")
        for rule in s.exec(select(Rule).where(Rule.camera_id == cam_id)).all():
            s.delete(rule)
        s.delete(cam)
        s.commit()
    _delete_alerts(cam_id)                       # with their snapshots and extracts
    preview_path(cam_id).unlink(missing_ok=True)
    if cam.kind == "file":
        video = Path(cam.source)
        if settings.videos_dir in video.parents:
            video.unlink(missing_ok=True)
    _changed("cameras")
    _changed("rules")
    _changed("alerts")
    return {"ok": True}


@router.put("/cameras/{cam_id}/zones")
def set_zones(cam_id: int, zones: list[Zone]) -> dict:
    names = [z.name for z in zones]
    if len(set(names)) != len(names):
        raise HTTPException(400, "Two zones have the same name")
    with session() as s:
        cam = s.get(Camera, cam_id)
        if not cam:
            raise HTTPException(404, "Camera not found")
        cam.zones = [z.model_dump(mode="json") for z in zones]
        s.add(cam)
        s.commit()
        s.refresh(cam)
    worker = manager.get(cam_id)
    if worker:
        worker.set_zones(cam.zones)
    _changed("cameras")
    return _camera_out(cam)


@router.post("/cameras/{cam_id}/zones/{zone}/reference")
def capture_reference(cam_id: int, zone: str) -> dict:
    worker = manager.get(cam_id)
    if not (worker and worker.capture_reference(zone)):
        cam = _get(Camera, cam_id)
        target = next((z for z in cam.zones or [] if z["name"] == zone), None)
        frame = _still_frame(cam)
        if target is None or frame is None:
            raise HTTPException(409, "No image is available for this camera yet, or the zone does not exist")
        import cv2

        from .vision import zone_reference
        cv2.imwrite(str(ref_path(cam_id, zone)), zone_reference(frame, target))
    _changed("cameras")
    return {"ok": True}


@router.get("/cameras/{cam_id}/snapshot.jpg")
def snapshot(cam_id: int, raw: bool = False) -> Response:
    """Latest frame; raw=1 returns it without boxes and zones (used by the zone editor)."""
    import cv2

    worker = manager.get(cam_id)
    if worker and worker.latest_jpeg is not None:
        data = worker.latest_jpeg
        if raw:
            data = cv2.imencode(".jpg", worker.latest_frame, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()
    else:   # analysis not started: first frame of the recorded video
        frame = _still_frame(_get(Camera, cam_id))
        if frame is None:
            raise HTTPException(404, "No image available yet")
        data = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@router.get("/cameras/{cam_id}/stream")
async def stream(cam_id: int) -> StreamingResponse:
    """Annotated live view as MJPEG (works in a plain <img> tag)."""
    async def frames():
        seq = -1
        while True:
            worker = manager.get(cam_id)
            if worker and worker.latest_jpeg is not None and worker.frame_seq != seq:
                seq = worker.frame_seq
                jpg = worker.latest_jpeg
                yield b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(jpg)).encode() + b"\r\n\r\n" + jpg + b"\r\n"
            await asyncio.sleep(0.08)

    return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=frame")


# ---------------------------------------------------------------- rules

class RuleIn(BaseModel):
    name: str = Field(min_length=1)
    camera_id: int
    use_case: str = "CUSTOM"
    enabled: bool = True
    definition: RuleDef
    source_prompt: Optional[str] = None


class RulePatch(BaseModel):
    name: Optional[str] = None
    enabled: Optional[bool] = None
    definition: Optional[RuleDef] = None


class PresetIn(BaseModel):
    camera_id: int
    use_case: str
    zones: dict[str, str] = {}
    params: dict[str, float] = {}


class PromptIn(BaseModel):
    camera_id: int
    prompt: str = Field(min_length=5)


def _check(definition: RuleDef, cam: Camera) -> dict:
    return validate_rule(definition, cam.zones or [], ai_gateway.ai_configured())


@router.get("/rules/capabilities")
def capabilities() -> dict:
    return {"metrics": METRICS_HELP, "presets": PRESETS}


@router.get("/rules")
def list_rules() -> list[dict]:
    with session() as s:
        rows = s.exec(select(Rule).order_by(Rule.id)).all()
    out = []
    for r in rows:
        data = r.model_dump(mode="json")
        data["name"] = preset_name(r.use_case, r.name)
        out.append(data)
    return out


@router.post("/rules/from-preset")
def preview_preset(body: PresetIn) -> dict:
    """Build (without saving) the rule of a POC use case for the chosen zones."""
    if body.use_case not in PRESETS:
        raise HTTPException(404, "Unknown use case")
    cam = _get(Camera, body.camera_id)
    try:
        definition = build_preset(body.use_case, body.zones, body.params)
    except KeyError as e:
        raise HTTPException(400, f"Missing zone for this use case: {e}") from e
    return {"name": PRESETS[body.use_case]["name"], "use_case": body.use_case,
            "definition": definition.model_dump(), "validation": _check(definition, cam)}


class QuestionIn(BaseModel):
    camera_id: int
    question: str = Field(min_length=5, max_length=300)


@router.post("/rules/from-question")
def rule_from_question(body: QuestionIn) -> dict:
    """A question about the whole picture, made into a rule as it is: no AI is needed to write it.

    Same answer as /rules/interpret, so the interface shows and saves it the same way.
    """
    cam = _get(Camera, body.camera_id)
    question = " ".join(body.question.split()).rstrip("?.! ") + "?"
    question = question[0].upper() + question[1:]
    definition = RuleDef(
        conditions=[],
        vlm=VlmStep(
            prompt=("These images are consecutive moments from a camera, in order. " + question
                    + " Answer detected=true only if it can be seen in these images."),
            scope="frame", required=True, frames=4, span_s=2.0, min_confidence=0.6,
            recheck_s=2.0, min_interval_s=0.0, max_parallel=16),
        cooldown_s=10, severity="warning", message=question)
    return {"name": question[:80], "use_case": "CUSTOM", "definition": definition.model_dump(),
            "validation": _check(definition, cam)}


@router.post("/rules/interpret")
async def interpret(body: PromptIn) -> dict:
    """Natural-language instruction -> proposed rule (not saved until the user confirms)."""
    cam = _get(Camera, body.camera_id)
    try:
        out = await asyncio.to_thread(ai_gateway.interpret_rule, body.prompt, cam.zones or [])
    except ai_gateway.AIError as e:
        # not a 502: the browser takes that for a server that is starting and tries again
        raise HTTPException(422, f"The AI could not turn this into a rule: {e}") from e
    definition: RuleDef = out["definition"]
    return {"name": out["name"], "use_case": "CUSTOM", "definition": definition.model_dump(),
            "validation": _check(definition, cam), "latency_s": out["latency_s"], "model": out["model"]}


@router.post("/rules")
def create_rule(body: RuleIn) -> dict:
    cam = _get(Camera, body.camera_id)
    validation = _check(body.definition, cam)
    if not validation["valid"]:
        raise HTTPException(422, {"message": "This rule cannot run", **validation})
    rule = Rule(name=body.name, camera_id=body.camera_id, use_case=body.use_case, enabled=body.enabled,
                definition=body.definition.model_dump(), source_prompt=body.source_prompt)
    with session() as s:
        s.add(rule)
        s.commit()
        s.refresh(rule)
    manager.reload_rules(rule.camera_id)
    _changed("rules")
    return {"rule": rule.model_dump(mode="json"), "validation": validation}


@router.patch("/rules/{rule_id}")
def update_rule(rule_id: int, body: RulePatch) -> Rule:
    with session() as s:
        rule = s.get(Rule, rule_id)
        if not rule:
            raise HTTPException(404, "Rule not found")
        if body.name is not None:
            rule.name = body.name
        if body.enabled is not None:
            rule.enabled = body.enabled
        if body.definition is not None:
            validation = _check(body.definition, _get(Camera, rule.camera_id))
            if not validation["valid"]:
                raise HTTPException(422, {"message": "This rule cannot run", **validation})
            rule.definition = body.definition.model_dump()
        s.add(rule)
        s.commit()
        s.refresh(rule)
    manager.reload_rules(rule.camera_id)
    _changed("rules")
    return rule


@router.delete("/rules/{rule_id}")
def delete_rule(rule_id: int) -> dict:
    with session() as s:
        rule = s.get(Rule, rule_id)
        if not rule:
            raise HTTPException(404, "Rule not found")
        cam_id = rule.camera_id
        s.delete(rule)
        s.commit()
    manager.reload_rules(cam_id)
    _changed("rules")
    return {"ok": True}


# ---------------------------------------------------------------- alerts

class ReviewIn(BaseModel):
    status: str = Field(pattern="^(new|confirmed|rejected)$")
    note: Optional[str] = None


@router.get("/alerts")
def list_alerts(status: Optional[str] = None, use_case: Optional[str] = None,
                camera_id: Optional[int] = None, limit: int = 100) -> list[Alert]:
    query = select(Alert).order_by(Alert.id.desc()).limit(min(limit, 500))
    if status:
        query = query.where(Alert.status == status)
    if use_case:
        query = query.where(Alert.use_case == use_case)
    if camera_id:
        query = query.where(Alert.camera_id == camera_id)
    with session() as s:
        return s.exec(query).all()


@router.get("/alerts/stats")
def alert_stats() -> dict:
    with session() as s:
        by_case = s.exec(select(Alert.use_case, func.count()).group_by(Alert.use_case)).all()
        by_status = s.exec(select(Alert.status, func.count()).group_by(Alert.status)).all()
    return {"by_use_case": dict(by_case), "by_status": dict(by_status)}


@router.patch("/alerts/{alert_id}")
def review_alert(alert_id: int, body: ReviewIn) -> Alert:
    """Human verification: confirm or reject an alert (the basis for precision figures)."""
    with session() as s:
        alert = s.get(Alert, alert_id)
        if not alert:
            raise HTTPException(404, "Alert not found")
        alert.status, alert.review_note, alert.reviewed_at = body.status, body.note, utcnow()
        s.add(alert)
        s.commit()
        s.refresh(alert)
    _changed("alerts")
    return alert


# ---------------------------------------------------------------- AI settings

class AIConfigIn(BaseModel):
    base_url: str = ""
    api_key: Optional[str] = None      # None: keep the stored key
    model: str = "qwen-vl"
    enabled: bool = True


def _ai_out() -> dict:
    cfg = ai_gateway.ai_config()
    return {"base_url": cfg["base_url"], "model": cfg["model"], "enabled": cfg["enabled"],
            "has_api_key": bool(cfg.get("api_key")), "configured": ai_gateway.ai_configured(),
            "key_hint": cfg["key_hint"], "key_source": cfg["key_source"], "env_only": settings.ai_env_only}


@router.get("/ai/config")
def get_ai_config() -> dict:
    return _ai_out()


@router.put("/ai/config")
def put_ai_config(body: AIConfigIn) -> dict:
    if settings.ai_env_only:
        raise HTTPException(409, "The AI settings are fixed by the server configuration.")
    stored: dict[str, Any] = get_setting("ai")
    base_url = body.base_url.strip().rstrip("/")
    if base_url and not base_url.startswith(("http://", "https://")):
        raise HTTPException(400, "The API address must start with http:// or https://")
    if base_url and urlparse(base_url).path in ("", "/"):
        base_url += "/v1"            # pasted without its /v1: the usual slip
    stored.update(base_url=base_url, model=body.model.strip(), enabled=body.enabled)
    if body.api_key is not None:
        stored["api_key"] = body.api_key.strip()
    set_setting("ai", stored)
    ai_gateway.engine_reset()
    return _ai_out()


class TuningIn(BaseModel):
    detect_fps: Optional[int] = None
    skip_walkers: Optional[bool] = None


@router.get("/tuning")
def read_tuning() -> dict:
    """Cost settings (see app/tuning.py). They apply to the next scan."""
    return get_tuning()


@router.put("/tuning")
def write_tuning(body: TuningIn) -> dict:
    return set_tuning(body.model_dump(exclude_none=True))


@router.get("/ai/status")
def ai_status() -> dict:
    """Is the model server off, asleep, waking, being tested, ready or failed."""
    return ai_gateway.engine_status()


@router.post("/ai/wake")
def ai_wake() -> dict:
    """Start the model server if it sleeps, then test it with an image. Progress: GET /ai/status and /ws."""
    try:
        return ai_gateway.wake()
    except ai_gateway.AIError as e:
        raise HTTPException(409, str(e)) from e


@router.post("/ai/test")
async def test_ai() -> dict:
    return await asyncio.to_thread(ai_gateway.health)
