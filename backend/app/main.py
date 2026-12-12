"""FrameSense POC backend: FastAPI application."""
import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

from .api import router
from .config import settings
from .db import init_db
from .hub import hub
from .pipeline import manager

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(app: FastAPI):
    hub.loop = asyncio.get_running_loop()
    manager.start_all()
    yield
    manager.stop_all()


init_db()
app = FastAPI(title="FrameSense POC", version="0.1.0", lifespan=lifespan)
app.include_router(router)
app.mount("/media", StaticFiles(directory=settings.media_dir), name="media")


@app.websocket("/ws")
async def websocket(ws: WebSocket) -> None:
    await hub.connect(ws)
    try:
        while True:
            await ws.receive_text()   # keep-alive pings from the client
    except WebSocketDisconnect:
        pass
    finally:
        hub.disconnect(ws)
