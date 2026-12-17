"""FrameSense POC backend: FastAPI application."""
import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

from .api import router
from .auth import AuthMiddleware
from .auth import router as auth_router
from .config import APP_VERSION, settings
from .db import init_db
from .hub import hub
from .pipeline import manager

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


log = logging.getLogger("framesense")


async def _idle_watcher() -> None:
    """Demo mode: stop all analysis once no interface has been open for FS_IDLE_PAUSE_MIN minutes.

    A paused instance uses no CPU, calls no AI model and sends nothing out, which also lets hosts
    that sleep idle containers (Railway serverless) put it to sleep.
    """
    loop = asyncio.get_running_loop()
    last_seen = loop.time()
    while True:
        await asyncio.sleep(15)
        if hub.clients or manager.scanning():     # a scan is finite: it is never cut short by a closed tab
            last_seen = loop.time()
        elif manager.workers and loop.time() - last_seen > settings.idle_pause_min * 60:
            log.info("no interface open for %s min: pausing analysis", settings.idle_pause_min)
            await asyncio.to_thread(manager.stop_all)


@asynccontextmanager
async def lifespan(app: FastAPI):
    hub.loop = asyncio.get_running_loop()
    from .ai_gateway import ai_config
    from .db import get_setting, reset_all, set_setting
    marker = settings.data_dir / ".reset-done"
    if settings.reset_token and (marker.read_text().strip() if marker.exists() else "") != settings.reset_token:
        # a fresh start asked for by setting FS_RESET_TOKEN: done once per value of the token
        log.warning("Reset: all data deleted %s", reset_all(keep_ai_settings=True))
        marker.write_text(settings.reset_token)
    if "openrouter.ai" in (get_setting("ai").get("base_url") or ""):
        set_setting("ai", {})      # settings saved for the hosted provider used before version 4
        log.info("AI settings of the former hosted provider removed")
    cfg = ai_config()
    log.info("FrameSense version %s", APP_VERSION)
    log.info("AI engine: url=%s model=%s key=…%s (source: %s)", cfg["base_url"] or "-", cfg["model"],
             cfg["key_hint"] or "none", cfg["key_source"] or "none")
    watcher = None
    if settings.idle_pause_min > 0:
        watcher = asyncio.create_task(_idle_watcher())   # start paused: analysis begins when someone connects
    else:
        manager.start_all()
    yield
    if watcher:
        watcher.cancel()
    manager.stop_all()


init_db()
app = FastAPI(title="FrameSense POC", version=APP_VERSION, lifespan=lifespan)
app.add_middleware(AuthMiddleware)
app.include_router(auth_router)
app.include_router(router)
app.mount("/media", StaticFiles(directory=settings.media_dir), name="media")


@app.websocket("/ws")
async def websocket(ws: WebSocket) -> None:
    await hub.connect(ws)
    if settings.idle_pause_min > 0:      # someone is watching: make sure analysis is running
        started = await asyncio.to_thread(manager.resume)
        if started:
            log.info("interface connected: resumed %s camera(s)", started)
    try:
        while True:
            await ws.receive_text()   # keep-alive pings from the client
    except WebSocketDisconnect:
        pass
    finally:
        hub.disconnect(ws)


# Single-container deployments: the backend also serves the built interface.
if settings.static_dir and Path(settings.static_dir).is_dir():
    app.mount("/", StaticFiles(directory=settings.static_dir, html=True), name="web")
