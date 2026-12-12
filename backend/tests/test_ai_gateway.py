"""AI gateway tests against a fake OpenAI-compatible server."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import numpy as np
import pytest

from app import ai_gateway

REPLIES: list[str] = []
REQUESTS: list[dict] = []


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        REQUESTS.append(body)
        payload = json.dumps({"choices": [{"message": {"content": REPLIES.pop(0)}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


@pytest.fixture()
def fake_vlm(monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    cfg = {"base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "k", "model": "qwen-vl", "enabled": True}
    monkeypatch.setattr(ai_gateway, "ai_config", lambda: cfg)
    REPLIES.clear(), REQUESTS.clear()
    yield
    server.shutdown()


def test_extract_json_handles_fences_prose_and_nested_braces():
    text = 'Voici :\n```json\n{"detected": true, "explanation": "sac {ouvert}", "n": {"a": 1}}\n``` fin'
    assert ai_gateway.extract_json(text)["n"] == {"a": 1}
    with pytest.raises(ai_gateway.AIError):
        ai_gateway.extract_json("pas de json")


def test_analyze_normalises_answer_and_sends_images(fake_vlm):
    REPLIES.append('```json\n{"detected": "oui", "confidence": "0.82", "explanation": "Produit glissé dans un sac"}\n```')
    img = np.zeros((1200, 1600, 3), np.uint8)
    out = ai_gateway.analyze("question", [img, img, img])
    assert out["detected"] is True and out["confidence"] == 0.82 and out["images"] == 3
    content = REQUESTS[0]["messages"][1]["content"]
    assert [c["type"] for c in content] == ["text", "image_url", "image_url", "image_url"]
    assert content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_interpret_rule_validates_the_proposal(fake_vlm):
    REPLIES.append(json.dumps({"name": "File longue", "definition": {
        "conditions": [{"metric": "count", "zone": "file", "op": ">", "value": 4}],
        "duration_s": 15, "severity": "warning", "message": "File longue"}}))
    out = ai_gateway.interpret_rule("Alerte si plus de 4 personnes dans la file pendant 15 s", [{"name": "file"}])
    assert out["definition"].conditions[0].value == 4 and out["definition"].duration_s == 15
    REPLIES.append(json.dumps({"definition": {"conditions": [{"metric": "telepathy", "op": ">", "value": 1}]}}))
    with pytest.raises(ai_gateway.AIError):
        ai_gateway.interpret_rule("consigne impossible", [])
