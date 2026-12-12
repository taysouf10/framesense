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
    "Tu es un analyste de vidéosurveillance pour la grande distribution. "
    "Tu observes uniquement ce qui est visible, sans supposer l'intention des personnes. "
    'Réponds uniquement avec un objet JSON : {"detected": true|false, "confidence": nombre entre 0 et 1, '
    '"explanation": "une phrase en français décrivant ce qui est visible"}.'
)

RULE_SYSTEM = """Tu convertis une consigne en français en règle de vidéosurveillance au format JSON.
Réponds uniquement avec un objet JSON de la forme :
{"name": "titre court", "definition": {
  "conditions": [{"metric": "...", "zone": "nom de zone ou null", "op": ">|>=|<|<=|==|!=", "value": nombre}],
  "duration_s": secondes pendant lesquelles les conditions doivent rester vraies,
  "vlm": null ou {"prompt": "question fermée posée au modèle de vision", "scope": "frame|zone|person",
          "zone": "nom ou null", "frames": 1 à 8, "span_s": secondes, "required": true|false},
  "cooldown_s": secondes avant une nouvelle alerte identique,
  "severity": "info|warning|critical",
  "requires_review": true si une vérification humaine est nécessaire (toujours pour une suspicion de vol),
  "message": "texte de l'alerte"}}
Métriques disponibles :
%(metrics)s
Zones disponibles sur la caméra : %(zones)s
N'utilise que ces métriques et ces zones. Toutes les conditions sont combinées par ET.
Si la consigne décrit un geste ou un objet que les métriques ne mesurent pas, utilise une condition de présence
(count ou max_dwell_s) et confie la vérification au bloc "vlm" avec "required": true.
Si la consigne est impossible avec ces capacités, réponds {"error": "explication"}."""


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
        raise AIError(f"Réponse sans JSON : {text[:200]}")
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
                    raise AIError(f"JSON invalide : {e}") from e
    raise AIError("JSON incomplet dans la réponse du modèle")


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
        raise AIError("Moteur IA non configuré")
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
        raise AIError(f"Erreur HTTP {e.response.status_code} du moteur IA : {e.response.text[:200]}") from e
    except (httpx.HTTPError, KeyError, ValueError) as e:
        raise AIError(f"Moteur IA injoignable ou réponse inattendue : {e}") from e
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
        detected = detected.strip().lower() in ("true", "oui", "yes", "1")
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
        "zones": ", ".join(z["name"] for z in zones) or "(aucune zone définie)",
    }
    text, latency, model = _chat([{"role": "system", "content": system},
                                  {"role": "user", "content": prompt}], max_tokens=700)
    data = extract_json(text)
    if data.get("error"):
        raise AIError(str(data["error"]))
    try:
        definition = RuleDef.model_validate(data.get("definition", data))
    except Exception as e:
        raise AIError(f"Le modèle a proposé une règle invalide : {e}") from e
    return {"name": str(data.get("name") or prompt[:60]), "definition": definition,
            "latency_s": latency, "model": model}


def health() -> dict:
    cfg = ai_config()
    if not cfg["base_url"]:
        return {"ok": False, "detail": "Aucune URL configurée"}
    try:
        text, latency, model = _chat(
            [{"role": "user", "content": 'Réponds avec le JSON {"ok": true}.'}], max_tokens=20)
        return {"ok": True, "latency_s": latency, "model": model, "detail": text.strip()[:100]}
    except AIError as e:
        return {"ok": False, "detail": str(e)}
