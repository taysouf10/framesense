"""Client of the people-detection service (app/detect_service.py running next to a GPU).

A recorded video is uploaded once; the people found on each frame come back while the GPU works
through the file. The scan on this side replays the file with those results instead of running
the detector here, which is what makes "every frame" affordable on a server without a GPU.
"""
from __future__ import annotations

import logging
import threading
import time
from urllib.parse import urlparse

import httpx

from .config import settings
from .vision import Person

log = logging.getLogger("framesense.remote")


def service_url(vlm_base_url: str) -> str:
    """Address of the detection service: set explicitly, or deduced from the model server's.

    Both are deployed together by gpu/qwen_vlm.py, as ...-serve.modal.run and ...-detect.modal.run.
    """
    if settings.detect_url:
        return settings.detect_url.rstrip("/")
    parsed = urlparse(vlm_base_url or "")
    host = parsed.hostname or ""
    label = host.split(".")[0]
    if host.endswith(".modal.run") and label.endswith("-serve"):
        return f"{parsed.scheme}://{label[:-len('-serve')]}-detect{host[len(label):]}"
    return ""


class RemoteDetectionError(RuntimeError):
    pass


class RemoteDetection:
    """One video being detected remotely. `people(n)` returns who is on frame n, waiting if needed."""

    def __init__(self, base_url: str, api_key: str, path: str, width: int, pose: bool,
                 stop_event: threading.Event, step: int = 1) -> None:
        self.base_url, self.path, self.width, self.pose = base_url.rstrip("/"), path, width, pose
        self.step = max(step, 1)             # the GPU looks at one frame in `step`
        self.headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self.stop_event = stop_event
        self.frames: dict[int, list] = {}
        self.covered = 0                     # every frame up to this number has been detected
        self.total = 0
        self.fps = 0.0
        self.size = (0, 0)
        self.done = False
        self.error = ""
        self.stage = "starting"              # starting | uploading | detecting | done
        self.elapsed_s = 0.0
        self._cond = threading.Condition()
        self._job: str | None = None
        self._thread = threading.Thread(target=self._run, name="remote-detect", daemon=True)

    # ------------------------------------------------------------ availability

    def available(self, timeout: float = 240.0) -> bool:
        """True when the service answers. A sleeping GPU is started by this call and given time."""
        deadline = time.monotonic() + timeout
        while not self.stop_event.is_set() and time.monotonic() < deadline:
            try:
                with httpx.Client(timeout=httpx.Timeout(60, connect=10), follow_redirects=True) as client:
                    r = client.get(f"{self.base_url}/health", headers=self.headers)
                if r.status_code == 200:
                    return True
                if r.status_code < 500 and r.status_code not in (408, 425, 429):
                    log.info("detection service not usable (HTTP %s): detecting on this machine", r.status_code)
                    return False
            except (httpx.ConnectError, httpx.ConnectTimeout) as e:
                log.info("detection service unreachable (%s): detecting on this machine", e)
                return False
            except httpx.HTTPError:
                pass                          # accepted and waiting for the GPU: ask again
            self.stop_event.wait(2)
        return False

    def start(self) -> None:
        self._thread.start()

    # ------------------------------------------------------------ results

    def people(self, number: int) -> list[Person]:
        """Who is on frame `number` (1 = first frame). Blocks until the GPU has got that far."""
        with self._cond:
            while self.covered < number and not self.done and not self.error:
                if self.stop_event.is_set():
                    raise RemoteDetectionError("stopped")
                self._cond.wait(0.25)
            if self.error:
                raise RemoteDetectionError(self.error)
            rows = self.frames.pop(number, None)
        if not rows:
            return []
        return [Person(tid=int(r[0]), box=(float(r[1]), float(r[2]), float(r[3]), float(r[4])),
                       conf=float(r[5]), fallen=bool(r[6])) for r in rows]

    def progress(self) -> float | None:
        return round(min(self.covered / self.total, 1.0), 3) if self.total else None

    def cancel(self) -> None:
        if self._job and not self.done:
            try:
                httpx.delete(f"{self.base_url}/jobs/{self._job}", headers=self.headers, timeout=10)
            except httpx.HTTPError:
                pass

    # ------------------------------------------------------------ worker

    def _fail(self, message: str) -> None:
        with self._cond:
            self.error = message
            self._cond.notify_all()

    def _run(self) -> None:
        try:
            self.stage = "uploading"
            with open(self.path, "rb") as video, \
                    httpx.Client(timeout=httpx.Timeout(600, connect=20), follow_redirects=True) as client:
                r = client.post(f"{self.base_url}/jobs", params={"width": self.width, "pose": int(self.pose), "step": self.step},
                                headers={**self.headers, "Content-Type": "application/octet-stream"},
                                content=iter(lambda: video.read(1 << 20), b""))
            r.raise_for_status()
            self._job = r.json()["job"]
            self.stage = "detecting"
            cursor, failures = 0, 0
            with httpx.Client(timeout=httpx.Timeout(30, connect=10), follow_redirects=True) as client:
                while not self.stop_event.is_set():
                    try:
                        r = client.get(f"{self.base_url}/jobs/{self._job}", params={"after": cursor},
                                       headers=self.headers)
                        if r.status_code == 404:
                            raise RemoteDetectionError("the detection server restarted during the scan")
                        r.raise_for_status()
                        data, failures = r.json(), 0
                    except httpx.HTTPError as e:
                        failures += 1
                        if failures >= 8:
                            raise RemoteDetectionError(f"the detection server stopped answering ({e})") from e
                        self.stop_event.wait(1.5)
                        continue
                    cursor = data["next"]
                    with self._cond:
                        for number, rows in data["items"]:
                            self.frames[int(number)] = rows
                        self.total, self.fps = data["total"], data["fps"]
                        self.size = (data["width"], data["height"])
                        self.elapsed_s = data.get("elapsed_s", 0.0)
                        self.covered = data["frames"]
                        if data["state"] == "done":
                            self.done, self.stage = True, "done"
                        elif data["state"] != "running":
                            self.error = data.get("error") or f"detection {data['state']}"
                        self._cond.notify_all()
                    if self.done or self.error:
                        break
                    self.stop_event.wait(0.4)
            if self.stop_event.is_set():
                self.cancel()
        except RemoteDetectionError as e:
            self._fail(str(e))
        except Exception as e:
            log.exception("remote detection failed")
            self._fail(f"detection on the GPU failed ({e})")
