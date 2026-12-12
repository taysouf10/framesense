"""WebSocket hub: worker threads publish, browser clients receive."""
import asyncio
import json

from fastapi import WebSocket


class Hub:
    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()
        self.loop: asyncio.AbstractEventLoop | None = None

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self.clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self.clients.discard(ws)

    async def _broadcast(self, text: str) -> None:
        for ws in list(self.clients):
            try:
                await ws.send_text(text)
            except Exception:
                self.clients.discard(ws)

    def publish(self, message: dict) -> None:
        """Thread-safe: may be called from any worker thread."""
        if self.loop is None or not self.clients:
            return
        text = json.dumps(message, default=str)
        asyncio.run_coroutine_threadsafe(self._broadcast(text), self.loop)


hub = Hub()
