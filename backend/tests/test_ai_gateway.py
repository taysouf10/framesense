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


# ---------------------------------------------------------------- waking an on-demand GPU

class SleepyHandler(BaseHTTPRequestHandler):
    """A model server that needs a moment to start: 503 until then, like a GPU that is cold."""
    ready_at = 0.0
    key = "k"
    chats: list[int] = []
    reply = '{"detected": true, "confidence": 0.9, "explanation": "a red disc"}'

    def _send(self, code, obj):
        payload = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _gate(self) -> bool:
        import time
        if time.monotonic() < type(self).ready_at:
            self._send(503, {"error": "starting"})
            return False
        if self.headers.get("Authorization") != f"Bearer {type(self).key}":
            self._send(401, {"error": "unauthorized"})
            return False
        return True

    def do_GET(self):
        if self._gate():
            self._send(200, {"data": [{"id": "qwen-vl"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self._gate():
            content = body["messages"][-1]["content"]
            type(self).chats.append(sum(1 for part in content if part["type"] == "image_url"))
            self._send(200, {"choices": [{"message": {"content": type(self).reply}}]})

    def log_message(self, *args):
        pass


@pytest.fixture()
def sleepy(monkeypatch):
    import time
    server = HTTPServer(("127.0.0.1", 0), SleepyHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    cfg = {"base_url": f"http://127.0.0.1:{server.server_port}/v1", "api_key": "k", "model": "qwen-vl", "enabled": True}
    monkeypatch.setattr(ai_gateway, "ai_config", lambda: cfg)
    SleepyHandler.ready_at = time.monotonic() + 4        # the wake-up loop asks again every 3 s
    SleepyHandler.chats = []
    ai_gateway.engine_reset()
    yield cfg
    ai_gateway.engine_reset()
    server.shutdown()


def test_wake_waits_for_a_cold_server_then_proves_it_with_an_image(sleepy):
    assert ai_gateway.engine_status()["state"] == "asleep"
    assert ai_gateway.wake()["state"] == "waking"
    assert not ai_gateway.accepting()
    ready, reason = ai_gateway.ensure_ready()
    status = ai_gateway.engine_status()
    assert ready and reason == ""
    assert status["state"] == "ready" and status["latency_s"] is not None and status["warning"] == ""
    assert SleepyHandler.chats == [1, 1]                  # two real requests with the test image
    ai_gateway.ensure_ready()                             # already awake: nothing more is sent
    assert SleepyHandler.chats == [1, 1]


def test_a_failed_request_makes_the_engine_unknown_again(sleepy):
    SleepyHandler.ready_at = 0
    assert ai_gateway.ensure_ready() == (True, "")
    ai_gateway.invalidate()
    assert ai_gateway.engine_status()["state"] == "asleep"


def test_wake_reports_a_refused_key(sleepy):
    SleepyHandler.ready_at = 0
    sleepy["api_key"] = "wrong"
    ready, reason = ai_gateway.ensure_ready()
    assert not ready and "refused the key" in reason
    assert ai_gateway.engine_status()["state"] == "failed"


def test_wake_reports_a_model_that_is_not_served(sleepy):
    SleepyHandler.ready_at = 0
    sleepy["model"] = "other-model"
    ready, reason = ai_gateway.ensure_ready()
    assert not ready and "not served" in reason and "qwen-vl" in reason


def test_wake_fails_at_once_when_nothing_listens_locally(sleepy):
    sleepy["base_url"] = "http://127.0.0.1:9/v1"
    ready, reason = ai_gateway.ensure_ready()
    assert not ready and "Nothing is listening" in reason


def test_wake_warns_when_the_model_does_not_see_the_test_image(sleepy):
    SleepyHandler.ready_at = 0
    SleepyHandler.reply = '{"detected": false, "confidence": 0.9, "explanation": "nothing"}'
    try:
        assert ai_gateway.ensure_ready() == (True, "")
        assert "vision model" in ai_gateway.engine_status()["warning"]
    finally:
        SleepyHandler.reply = '{"detected": true, "confidence": 0.9, "explanation": "a red disc"}'


def test_an_answer_without_json_is_its_own_kind_of_error():
    with pytest.raises(ai_gateway.AIAnswerError):
        ai_gateway.extract_json("I think so, maybe.")
    assert issubclass(ai_gateway.AIAnswerError, ai_gateway.AIError)


def test_an_instruction_about_something_other_than_people_becomes_a_question_on_the_picture(monkeypatch):
    answer = json.dumps({"name": "Red car", "definition": {"conditions": [], "vlm": {
        "prompt": "Is a red car visible?", "scope": "frame", "required": True, "frames": 2, "span_s": 1},
        "cooldown_s": 60, "severity": "info", "message": "A red car passed by."}})
    monkeypatch.setattr(ai_gateway, "_chat", lambda *a, **k: (answer, 0.5, "qwen-vl"))
    out = ai_gateway.interpret_rule("a red car passed by ?", [])
    d = out["definition"]
    assert d.conditions == [] and d.vlm.required and d.vlm.scope == "frame"
    assert (d.vlm.recheck_s, d.vlm.frames, d.vlm.max_parallel, d.cooldown_s) == (2.0, 4, 16, 10)
    from app.rules.schema import validate_rule
    assert validate_rule(d, [], ai_configured=True)["valid"]


def test_a_rule_with_no_condition_and_no_mandatory_question_is_refused():
    from app.rules.schema import RuleDef, validate_rule
    assert not validate_rule(RuleDef(conditions=[]), [], ai_configured=True)["valid"]


def test_a_question_about_the_picture_becomes_a_rule_without_calling_any_model(monkeypatch, tmp_path):
    from app import api, db
    monkeypatch.setattr(db.settings, "data_dir", tmp_path)
    db.init_db()
    with db.session() as s:
        cam = db.Camera(name="street", kind="file", source="x.mp4")
        s.add(cam); s.commit(); s.refresh(cam)
    monkeypatch.setattr(ai_gateway, "_chat", lambda *a, **k: (_ for _ in ()).throw(AssertionError("model called")))
    out = api.rule_from_question(api.QuestionIn(camera_id=cam.id, question="  a red car passed by ? "))
    v = out["definition"]["vlm"]
    assert out["name"] == "A red car passed by?" and out["definition"]["conditions"] == []
    assert "A red car passed by?" in v["prompt"] and v["required"] and v["scope"] == "frame" and v["recheck_s"] == 2.0
    assert out["validation"]["errors"] == [] or all("AI engine" in e for e in out["validation"]["errors"])
