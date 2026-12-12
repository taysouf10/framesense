"""Optional password protection (set FS_PASSWORD). Session kept in a signed, HttpOnly cookie."""
import asyncio
import hashlib
import hmac
from http.cookies import SimpleCookie

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .config import settings

COOKIE = "fs_session"
OPEN_PATHS = {"/api/login", "/api/logout", "/api/session", "/api/health"}
PROTECTED = ("/api/", "/media/", "/ws")
router = APIRouter(prefix="/api")


def _token() -> str:
    return hmac.new(settings.password.encode(), b"framesense-session-v1", hashlib.sha256).hexdigest()


def _authenticated(cookie_header: str) -> bool:
    if not settings.password:
        return True
    cookie = SimpleCookie()
    try:
        cookie.load(cookie_header)
    except Exception:
        return False
    value = cookie[COOKIE].value if COOKIE in cookie else ""
    return hmac.compare_digest(value, _token())


class AuthMiddleware:
    """Pure ASGI middleware so that streaming responses and WebSockets are covered too."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if settings.password and scope["type"] in ("http", "websocket"):
            path = scope["path"]
            if path.startswith(PROTECTED) and path not in OPEN_PATHS:
                headers = dict(scope.get("headers") or [])
                if not _authenticated(headers.get(b"cookie", b"").decode("latin-1")):
                    if scope["type"] == "websocket":
                        await send({"type": "websocket.close", "code": 4401})
                    else:
                        await JSONResponse({"detail": "Authentification requise"}, status_code=401)(scope, receive, send)
                    return
        await self.app(scope, receive, send)


class LoginIn(BaseModel):
    password: str


@router.get("/health")
def health() -> dict:
    return {"ok": True}


@router.get("/session")
def session_state(request: Request) -> dict:
    return {"auth_required": bool(settings.password),
            "authenticated": _authenticated(request.headers.get("cookie", ""))}


@router.post("/login")
async def login(body: LoginIn, request: Request, response: Response) -> dict:
    if not settings.password:
        return {"ok": True}
    if not hmac.compare_digest(body.password.encode(), settings.password.encode()):
        await asyncio.sleep(1.0)   # slows down guessing
        raise HTTPException(401, "Mot de passe incorrect")
    secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    response.set_cookie(COOKIE, _token(), max_age=7 * 24 * 3600, httponly=True, samesite="lax", secure=secure)
    return {"ok": True}


@router.post("/logout")
def logout(response: Response) -> dict:
    response.delete_cookie(COOKIE)
    return {"ok": True}
