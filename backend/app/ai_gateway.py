"""AI Gateway: single entry point to the multimodal model.

Speaks the OpenAI chat-completions protocol, so the same code drives
Qwen-VL served by vLLM on a cloud GPU (Modal), a local Ollama, or any
other compatible endpoint. Answers are normalised to strict JSON.
"""
from __future__ import annotations

import base64
import json
import re
import time

import cv2
import httpx
import numpy as np

from .config import settings
from .db import get_setting
from .rules.schema import METRICS_HELP, RuleDef

ANALYSIS_SYSTEM = (
    "You are a video-surveillance analyst for retail stores. "
    "You report only what is visible, without assuming people's intentions. "
    'Answer only with a JSON object: {"detected": true|false, "confidence": number between 0 and 1, '
    '"explanation": "one sentence in English describing what is visible"}.'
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
If the instruction describes a gesture or an object the metrics cannot measure, use a presence condition
(count or max_dwell_s) and leave the verification to the "vlm" block with "required": true.
If the instruction cannot be done with these capabilities, answer {"error": "explanation"}."""


class AIError(RuntimeError):
    pass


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
        raise AIError(f"The model answered without JSON: {text[:200]}")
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
                    raise AIError(f"Invalid JSON in the model answer: {e}") from e
    raise AIError("Incomplete JSON in the model answer")


def _encode(image: np.ndarray, max_side: int = 768) -> str:
    h, w = image.shape[:2]
    scale = max_side / max(h, w)
    if scale < 1:
        image = cv2.resize(image, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode()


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
            content = r.json()["choices"][0]["message"]["content"]
    except httpx.HTTPStatusError as e:
        raise AIError(f"HTTP error {e.response.status_code} from the AI engine: {e.response.text[:200]}") from e
    except (httpx.HTTPError, KeyError, ValueError) as e:
        raise AIError(f"AI engine unreachable or unexpected answer: {e}") from e
    return content, round(time.monotonic() - t0, 2), cfg["model"]


def analyze(prompt: str, images: list[np.ndarray]) -> dict:
    """Ask a closed question about one image or a short sequence. Returns normalised JSON."""
    content: list[dict] = [{"type": "text", "text": prompt}]
    content += [{"type": "image_url", "image_url": {"url": _encode(img)}} for img in images]
    text, latency, model = _chat([{"role": "system", "content": ANALYSIS_SYSTEM},
                                  {"role": "user", "content": content}])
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
            "latency_s": latency, "model": model, "images": len(images)}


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
