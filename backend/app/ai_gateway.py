"""AI Gateway: single entry point to the multimodal model.

Speaks the OpenAI chat-completions protocol, so the same code drives
Qwen-VL served by vLLM on a cloud GPU (Modal), a local Ollama, or any
other compatible endpoint. Answers are normalised to strict JSON.
"""
from __future__ import annotations

import base64
import json
import re
import threading
import time
from urllib.parse import urlparse

import cv2
import httpx
import numpy as np

from .config import settings
from .db import get_setting
from .hub import hub
from .rules.schema import METRICS_HELP, RuleDef

ANALYSIS_SYSTEM = (
    "You are a video-surveillance analyst for retail stores. "
    "You describe what the images show, without judging people's intentions. "
    'Answer only with a JSON object: {"detected": true|false, "confidence": number between 0 and 1, '
    '"explanation": "one short sentence in English (25 words at most) describing what is visible"}.'
)

RULE_SYSTEM = """You convert an instruction written in plain language into a video-surveillance rule in JSON.
Answer only with a JSON object of this form:
{"name": "short title", "definition": {
  "conditions": [{"metric": "...", "zone": "zone name or null", "op": ">|>=|<|<=|==|!=", "value": number}],
  "duration_s": seconds during which the conditions must stay true,
  "vlm": null or {"prompt": "closed question asked to the vision model", "scope": "frame|zone|person",
          "zone": "name or null", "frames": 1 to 8, "span_s": seconds, "required": true|false},
  "cooldown_s": seconds before the same alert may be raised again,
  "severity": "info|warning|critical",
  "requires_review": true when a human must verify (always for a theft suspicion),
  "message": "text of the alert, in English"}}
Available metrics:
%(metrics)s
Zones available on the camera: %(zones)s
Use only these metrics and zones. All conditions are combined with AND.
If the instruction describes a gesture of a person that the metrics cannot measure, use a presence condition
(count or max_dwell_s) and leave the verification to the "vlm" block with "required": true.
If the instruction is about something other than people (a vehicle, an animal, an object, smoke, a door,
the state of a place), the metrics cannot see it: use no condition at all ("conditions": []) and a "vlm" block
with "scope": "frame", "required": true, "frames": 4, "span_s": 2 and a closed question about the picture.
The picture is then examined every two seconds.
Answer {"error": "explanation"} only if the instruction is not something that can be seen in a video."""


class AIError(RuntimeError):
    pass


class AIAnswerError(AIError):
    """The model server answered, but not with something usable (no JSON, cut-off JSON)."""


def ai_config() -> dict:
    """Environment defaults, overridden by what the user saved in the interface."""
    cfg = {"base_url": settings.vlm_base_url, "api_key": settings.vlm_api_key,
           "model": settings.vlm_model, "enabled": True}
    stored = {} if settings.ai_env_only else {k: v for k, v in get_setting("ai").items() if v not in (None, "")}
    cfg.update(stored)
    cfg["base_url"] = (cfg["base_url"] or "").rstrip("/")
    cfg["api_key"] = (cfg.get("api_key") or "").strip()
    cfg["key_source"] = "interface" if stored.get("api_key") else ("env" if cfg["api_key"] else "")
    cfg["key_hint"] = cfg["api_key"][-4:] if len(cfg["api_key"]) >= 12 else ""
    return cfg


def ai_configured() -> bool:
    cfg = ai_config()
    return bool(cfg["enabled"] and cfg["base_url"])


def extract_json(text: str) -> dict:
    """Models wrap JSON in prose or code fences more often than one would like."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    start = text.find("{")
    if start < 0:
        raise AIAnswerError(f"The model answered without JSON: {text[:200]}")
    depth, in_str, esc = 0, False, False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            esc = ch == "\\" and not esc
            if ch == '"' and not esc:
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start:i + 1])
                except json.JSONDecodeError as e:
                    raise AIAnswerError(f"Invalid JSON in the model answer: {e}") from e
    raise AIAnswerError("Incomplete JSON in the model answer")


def _encode(image: np.ndarray, max_side: int = 768, min_side: int = 560) -> str:
    h, w = image.shape[:2]
    scale = max_side / max(h, w)
    if scale < 1:
        image = cv2.resize(image, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    elif max(h, w) < min_side:
        # A person cut out of a wide camera view is a small picture, and a vision model reads a small
        # picture with very few "tokens". Enlarged (3x at most), the same pixels get a finer look.
        scale = min(min_side / max(h, w), 3.0)
        image = cv2.resize(image, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_CUBIC)
    ok, buf = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode()


# ---------------------------------------------------------------- is the model server awake?
#
# An on-demand GPU sleeps when nobody calls it and needs minutes to start again. Nothing tells us
# from outside whether it is asleep (asking would wake it), so the state is deduced: it is "ready"
# while its last answer is more recent than its idle time, and unknown ("asleep") otherwise.
# wake() starts it, waits for the model to be loaded, then proves it with a real image request.

_lock = threading.Lock()
_wake_state: dict = {"phase": "idle", "started": 0.0, "message": "", "latency_s": None, "warning": ""}
_wake_thread: threading.Thread | None = None
_generation = 0          # bumped when the settings change: an older wake-up no longer counts
_last_ok = 0.0           # time.monotonic() of the last answer from the model, 0 = none yet


def _note_ok() -> None:
    global _last_ok
    _last_ok = time.monotonic()


def invalidate() -> None:
    """A request has just failed: stop assuming the model server is awake."""
    global _last_ok
    _last_ok = 0.0


def engine_reset() -> None:
    """The address, key or model changed: forget what was known about the previous server."""
    global _generation, _last_ok
    with _lock:
        _generation += 1
        _last_ok = 0.0
        _wake_state.update(phase="idle", message="", latency_s=None, warning="")
    hub.publish({"type": "ai_engine", **engine_status()})


def engine_status() -> dict:
    cfg = ai_config()
    now = time.monotonic()
    idle_s = max(settings.vlm_idle_min * 60, 60)
    with _lock:
        phase, started = _wake_state["phase"], _wake_state["started"]
        out = {"message": _wake_state["message"], "latency_s": _wake_state["latency_s"],
               "warning": _wake_state["warning"]}
    warm = bool(_last_ok) and now - _last_ok < idle_s - 30
    if not (cfg["enabled"] and cfg["base_url"]):
        state = "off"
    elif phase in ("waking", "testing"):
        state = phase
    elif warm:
        state = "ready"
    elif phase == "failed":
        state = "failed"
    else:
        state = "asleep"
    host = urlparse(cfg["base_url"]).hostname or ""
    from .remote_detect import service_url
    return {**out, "state": state, "gpu_detection": bool(settings.remote_detect and service_url(cfg["base_url"])), "idle_min": settings.vlm_idle_min, "model": cfg["model"],
            "elapsed_s": round(now - started) if state in ("waking", "testing") else None,
            "sleeps_in_s": round(idle_s - (now - _last_ok)) if state == "ready" else None,
            "local": host in ("localhost", "127.0.0.1", "::1", "host.docker.internal")}


def accepting() -> bool:
    """False while a wake-up is in progress: requests sent now would only pile up behind it."""
    with _lock:
        return _wake_state["phase"] not in ("waking", "testing")


def wake() -> dict:
    """Start the model server if it is asleep and test it. Returns at once; progress is in engine_status()."""
    global _wake_thread
    if not ai_configured():
        raise AIError("AI engine not configured")
    with _lock:
        if not (_wake_thread and _wake_thread.is_alive()):
            _wake_state.update(phase="waking", started=time.monotonic(), latency_s=None, warning="",
                               message="Wake-up call sent. Starting the GPU and loading the model")
            _wake_thread = threading.Thread(target=_wake_job, args=(_generation,), name="ai-wake", daemon=True)
            _wake_thread.start()
            threading.Thread(target=_warm_detection, name="detect-warm", daemon=True).start()
    status = engine_status()
    hub.publish({"type": "ai_engine", **status})
    return status


def _warm_detection() -> None:
    """Start the GPU that finds people at the same time as the model, so a scan does not wait for it."""
    from .remote_detect import service_url
    cfg = ai_config()
    url = service_url(cfg["base_url"])
    if not url or not settings.remote_detect:
        return
    headers = {"Authorization": f"Bearer {cfg['api_key']}"} if cfg.get("api_key") else {}
    try:
        httpx.get(f"{url}/health", headers=headers, timeout=httpx.Timeout(140, connect=10), follow_redirects=True)
    except httpx.HTTPError:
        pass            # only a head start: the scan checks again and falls back if it is not there


def ensure_ready(stop_event: threading.Event | None = None) -> tuple[bool, str]:
    """Block until the model server has answered a test request. Returns (ready, reason if not)."""
    state = engine_status()["state"]
    if state == "ready":
        return True, ""
    if state == "off":
        return False, "no AI engine is configured (see the GPU page)"
    try:
        wake()
    except AIError as e:
        return False, str(e)
    while True:
        status = engine_status()
        if status["state"] == "ready":
            return True, ""
        if status["state"] not in ("waking", "testing"):
            return False, status["message"] or "the AI engine did not start"
        if stop_event is None:
            time.sleep(0.5)
        elif stop_event.wait(0.5):
            return False, "stopped"


def _test_image() -> np.ndarray:
    image = np.full((360, 480, 3), 225, np.uint8)
    cv2.circle(image, (240, 180), 110, (30, 30, 220), -1)      # a red disc on a light background
    return image


def _wake_job(generation: int) -> None:
    def current() -> bool:
        return generation == _generation

    def report(**changes) -> None:
        if not current():
            return
        with _lock:
            _wake_state.update(changes)
        hub.publish({"type": "ai_engine", **engine_status()})

    cfg = ai_config()
    headers = {"Authorization": f"Bearer {cfg['api_key']}"} if cfg.get("api_key") else {}
    local = engine_status()["local"]
    deadline = time.monotonic() + settings.vlm_wake_timeout_s
    refused = 0
    try:
        # 1. the server answers: on an on-demand GPU this is the cold start (machine, then model load)
        while True:
            if not current():
                return
            if time.monotonic() > deadline:
                raise AIError(f"The GPU did not start within {settings.vlm_wake_timeout_s / 60:.0f} minutes. "
                              "Check the logs of the model server.")
            code, served = None, []
            try:
                with httpx.Client(timeout=httpx.Timeout(60, connect=10), follow_redirects=True) as client:
                    r = client.get(f"{cfg['base_url']}/models", headers=headers)
                code = r.status_code
                if code == 200:
                    try:
                        served = [str(m.get("id")) for m in r.json().get("data", [])]
                    except (ValueError, AttributeError):
                        served = []
            except (httpx.ConnectError, httpx.ConnectTimeout) as e:
                refused += 1
                if local or refused >= 5:
                    raise AIError("Nothing is listening at this address"
                                  + (" (is Ollama running?)" if local else f": {e}")) from e
            except httpx.HTTPError:
                refused = 0          # the request was accepted and is waiting for the GPU: keep waiting
            if code == 200:
                break
            if code in (401, 403):
                raise AIError(f"The AI engine refused the key (HTTP {code}). Check the API key.")
            if code == 404:
                raise AIError("Nothing answers at this address (HTTP 404). Check that it ends with /v1 "
                              "and that the model server is deployed.")
            if code is not None and code < 500 and code not in (408, 425, 429):
                raise AIError(f"Unexpected answer from the AI engine (HTTP {code}).")
            report()                 # refreshes the elapsed time shown in the interface
            time.sleep(3)
        if served and not any(s == cfg["model"] or s.startswith(cfg["model"] + ":") for s in served):
            raise AIError(f'The model "{cfg["model"]}" is not served at this address. '
                          f'Available: {", ".join(served[:5])}.')

        # 2. a real request with an image, twice: the first one after a start is slower than normal
        report(phase="testing", message="The model is loaded. Analysing a test image")
        question = "Is there a red circle in this image?"
        analyze(question, [_test_image()], timeout=300)
        result = analyze(question, [_test_image()], timeout=120)
        warning = "" if result["detected"] else (
            "The model answered but did not recognise the test image: check that it is a vision model.")
        if current():
            log_line = f"Ready: test image analysed in {result['latency_s']} s"
            with _lock:
                _wake_state.update(phase="idle", message=log_line, latency_s=result["latency_s"], warning=warning)
            hub.publish({"type": "ai_engine", **engine_status()})
    except AIError as e:
        invalidate()
        report(phase="failed", message=str(e))
    except Exception as e:  # never leave the state stuck on "waking"
        invalidate()
        report(phase="failed", message=f"Unexpected error while waking the AI engine: {e}")


def _chat(messages: list[dict], max_tokens: int = 400, timeout: float | None = None) -> tuple[str, float, str]:
    cfg = ai_config()
    if not (cfg["enabled"] and cfg["base_url"]):
        raise AIError("AI engine not configured")
    headers = {"Authorization": f"Bearer {cfg['api_key']}"} if cfg.get("api_key") else {}
    body = {"model": cfg["model"], "messages": messages, "temperature": 0, "max_tokens": max_tokens,
            "response_format": {"type": "json_object"}}
    t0 = time.monotonic()
    try:
        with httpx.Client(timeout=timeout or settings.vlm_timeout_s, follow_redirects=True) as client:
            r = client.post(f"{cfg['base_url']}/chat/completions", json=body, headers=headers)
            if r.status_code == 400:  # server without JSON mode: retry plain
                body.pop("response_format")
                r = client.post(f"{cfg['base_url']}/chat/completions", json=body, headers=headers)
            r.raise_for_status()
            answer = r.json()
            content = answer["choices"][0]["message"]["content"]
            _usage.last = answer.get("usage") or {}
    except httpx.HTTPStatusError as e:
        raise AIError(f"HTTP error {e.response.status_code} from the AI engine: {e.response.text[:200]}") from e
    except (httpx.HTTPError, KeyError, ValueError) as e:
        raise AIError(f"AI engine unreachable or unexpected answer: {e}") from e
    _note_ok()
    return content, round(time.monotonic() - t0, 2), cfg["model"]


_usage = threading.local()       # tokens of the last answer received by this thread


def analyze(prompt: str, images: list[np.ndarray], timeout: float | None = None) -> dict:
    """Ask a closed question about one image or a short sequence. Returns normalised JSON."""
    content: list[dict] = [{"type": "text", "text": prompt}]
    content += [{"type": "image_url", "image_url": {"url": _encode(img)}} for img in images]
    text, latency, model = _chat([{"role": "system", "content": ANALYSIS_SYSTEM},
                                  {"role": "user", "content": content}], max_tokens=200, timeout=timeout)
    data = extract_json(text)
    detected = data.get("detected")
    if isinstance(detected, str):
        detected = detected.strip().lower() in ("true", "yes", "oui", "1")
    try:
        confidence = min(max(float(data.get("confidence", 0.5)), 0.0), 1.0)
    except (TypeError, ValueError):
        confidence = 0.5
    return {"detected": bool(detected), "confidence": confidence,
            "explanation": str(data.get("explanation", ""))[:500],
            "latency_s": latency, "model": model, "images": len(images),
            "tokens_in": int(getattr(_usage, "last", {}).get("prompt_tokens") or 0),
            "tokens_out": int(getattr(_usage, "last", {}).get("completion_tokens") or 0)}


def interpret_rule(prompt: str, zones: list[dict]) -> dict:
    """Natural-language instruction -> {"name": ..., "definition": RuleDef}."""
    system = RULE_SYSTEM % {
        "metrics": "\n".join(f"- {k} : {v}" for k, v in METRICS_HELP.items()),
        "zones": ", ".join(z["name"] for z in zones) or "(no zone defined)",
    }
    text, latency, model = _chat([{"role": "system", "content": system},
                                  {"role": "user", "content": prompt}], max_tokens=700)
    data = extract_json(text)
    if data.get("error"):
        raise AIError(str(data["error"]))
    try:
        definition = RuleDef.model_validate(data.get("definition", data))
    except Exception as e:
        raise AIError(f"The model proposed an invalid rule: {e}") from e
    if not definition.conditions and definition.vlm:
        # a question about the whole picture, asked all along the video: every 2 s on 4 images, several
        # at once, and an event that lasts is one alert (the same answer within 10 s joins it)
        definition = definition.model_copy(update={
            "cooldown_s": min(definition.cooldown_s, 10) if definition.cooldown_s else 10,
            "vlm": definition.vlm.model_copy(update={
                "scope": "frame", "required": True, "frames": max(definition.vlm.frames, 4), "span_s": 2.0,
                "recheck_s": 2.0, "min_interval_s": 0.0, "max_parallel": 16})})
    return {"name": str(data.get("name") or prompt[:60]), "definition": definition,
            "latency_s": latency, "model": model}


def health() -> dict:
    cfg = ai_config()
    if not cfg["base_url"]:
        return {"ok": False, "detail": "No address configured"}
    try:
        text, latency, model = _chat(
            [{"role": "user", "content": 'Answer with the JSON {"ok": true}.'}], max_tokens=20)
        return {"ok": True, "latency_s": latency, "model": model, "detail": text.strip()[:100]}
    except AIError as e:
        return {"ok": False, "detail": str(e)}
