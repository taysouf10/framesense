"""The GPU detection service protocol, with a stand-in detector (no model needed)."""
import time

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import detect_service, remote_detect
from app.vision import Person


class FakeDetector:
    def __init__(self, track_fps=None):
        self.track_fps = track_fps

    def detect_batch(self, frames, with_pose=False):
        # one person on bright frames, nobody on dark ones
        return [[Person(tid=7, box=(10.0, 20.0, 60.0, 120.0), conf=0.9)] if f.mean() > 100 else [] for f in frames]


@pytest.fixture()
def video(tmp_path):
    path = str(tmp_path / "clip.mp4")
    out = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), 10, (320, 240))
    for i in range(40):                       # frames 1-20 bright (someone there), 21-40 dark
        out.write(np.full((240, 320, 3), 200 if i < 20 else 10, np.uint8))
    out.release()
    return path


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr(detect_service, "Detector", FakeDetector)
    return TestClient(detect_service.create_app("secret"))


def wait_done(client, job, auth):
    for _ in range(100):
        data = client.get(f"/jobs/{job}", headers=auth).json()
        if data["state"] != "running":
            return data
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_a_video_goes_in_and_every_frame_with_people_comes_out(client, video):
    auth = {"Authorization": "Bearer secret"}
    assert client.get("/health").status_code == 401
    assert client.get("/health", headers=auth).json()["ok"] is True
    job = client.post("/jobs?width=160", content=open(video, "rb").read(), headers=auth).json()["job"]
    data = wait_done(client, job, auth)
    assert data["state"] == "done" and data["frames"] == 40 and data["fps"] == 10
    assert (data["width"], data["height"]) == (160, 120)                  # reduced to the width asked for
    assert [n for n, _ in data["items"]] == list(range(1, 21))            # numbered from 1, only frames with people
    assert data["items"][0][1] == [[7, 10.0, 20.0, 60.0, 120.0, 0.9, 0]]
    later = client.get(f"/jobs/{job}?after=15", headers=auth).json()      # a poll only gets what is new
    assert [n for n, _ in later["items"]] == [16, 17, 18, 19, 20] and later["next"] == 20
    assert client.get("/jobs/unknown", headers=auth).status_code == 404


def test_an_empty_upload_is_refused(client):
    assert client.post("/jobs", content=b"", headers={"Authorization": "Bearer secret"}).status_code == 400


def test_the_detection_address_is_deduced_from_the_model_address(monkeypatch):
    monkeypatch.setattr(remote_detect.settings, "detect_url", "")
    url = remote_detect.service_url
    assert url("https://acme--framesense-qwen-serve.us-east.modal.run/v1") == "https://acme--framesense-qwen-detect.us-east.modal.run"
    assert url("https://acme--framesense-qwen-serve.modal.run/v1") == "https://acme--framesense-qwen-detect.modal.run"
    assert url("http://localhost:11434/v1") == "" and url("") == ""      # Ollama, or nothing: detect on this machine
    monkeypatch.setattr(remote_detect.settings, "detect_url", "http://gpu-box:8090/")
    assert url("http://localhost:11434/v1") == "http://gpu-box:8090"


def test_with_a_step_only_one_frame_in_n_is_looked_at_but_the_whole_video_is_covered(client, video):
    auth = {"Authorization": "Bearer secret"}
    job = client.post("/jobs?width=160&step=3", content=open(video, "rb").read(), headers=auth).json()["job"]
    data = wait_done(client, job, auth)
    assert data["state"] == "done" and data["frames"] == 40             # the count reaches the end of the video
    assert [n for n, _ in data["items"]] == [1, 4, 7, 10, 13, 16, 19]   # frames 1, 4, 7... of the bright part
