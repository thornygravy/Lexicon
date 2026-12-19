"""Sign-in: the guard that protects every route once an account exists, and the routes for accounts.

While there are no accounts at all, Lexicon is open and nothing here gets in the way, which is how it has always
worked. The first account comes from LEXICON_USER and LEXICON_PASSWORD (or `python -m app.users add`), never from
a visitor, so a freshly exposed instance can't be claimed by whoever finds it first.
"""

from __future__ import annotations

import logging
import re

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.datastructures import MutableHeaders
from starlette.concurrency import run_in_threadpool

from .auth import Auth, AuthError, public_user
from .config import Settings

log = logging.getLogger("lexicon.auth")

COOKIE = "lexicon_session"
CSRF_HEADER = b"x-lexicon-request"  # the page sends this on everything that changes something; another site can't
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
OPEN_PATHS = {"/", "/healthz", "/api/auth/state", "/api/auth/login", "/api/auth/code"}  # needed to reach the sign-in screen

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "SAMEORIGIN",  # documents are shown in frames of this same site, nobody else may frame it
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}


def _header(scope, name: bytes) -> str:
    for key, value in scope["headers"]:
        if key == name:
            return value.decode("latin-1")
    return ""


def _cookie(scope, name: str) -> str:
    for part in _header(scope, b"cookie").split(";"):
        key, _, value = part.strip().partition("=")
        if key == name:
            return value
    return ""


def client_ip(scope) -> str:
    client = scope.get("client")
    return client[0] if client else "unknown"


class GuardMiddleware:
    """Works out who is asking, keeps strangers out of everything but the sign-in screen, refuses requests that
    change something unless they come from Lexicon's own page, and adds the security headers."""

    def __init__(self, app, auth: Auth):
        self.app = app
        self.auth = auth

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path, method = scope["path"], scope["method"]
        enabled = await run_in_threadpool(self.auth.enabled)
        user = None
        if enabled:
            token = _cookie(scope, COOKIE)
            if token:
                user = await run_in_threadpool(self.auth.session_user, token)
        scope["lexicon_enabled"] = enabled
        scope["lexicon_user"] = user
        send = self._hardened(scope, send, private=enabled and path.startswith("/api/"))

        refusal = None
        if enabled and path.startswith("/api/") and method not in SAFE_METHODS and not _header(scope, CSRF_HEADER):
            refusal = JSONResponse({"detail": "This request didn't come from Lexicon's own page."}, status_code=403)
        elif enabled and user is None and path not in OPEN_PATHS and not path.startswith("/static/"):
            refusal = JSONResponse({"detail": "Sign in to continue."}, status_code=401)
        if refusal:
            await refusal(scope, receive, send)
            return
        await self.app(scope, receive, send)

    @staticmethod
    def _hardened(scope, send, private: bool):
        https = scope.get("scheme") == "https"

        async def wrapped(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for key, value in SECURITY_HEADERS.items():
                    if key not in headers:
                        headers[key] = value
                if https and "strict-transport-security" not in headers:
                    headers["Strict-Transport-Security"] = "max-age=15552000"
                if private:  # a CDN or tunnel in front must never keep and share a signed-in response
                    kept = headers.get("cache-control", "")
                    if not kept:
                        headers["Cache-Control"] = "private"
                    elif "private" not in kept and "no-store" not in kept:
                        headers["Cache-Control"] = kept.replace("public", "private") if "public" in kept else kept + ", private"
            await send(message)

        return wrapped


# ------------------------------------------------------------------------------------------------ bodies


class Login(BaseModel):
    username: str = Field(max_length=200)
    password: str = Field(max_length=1000)


class CodeStep(BaseModel):
    challenge: str = Field(max_length=200)
    code: str = Field(max_length=64)


class ChangePassword(BaseModel):
    current: str = Field(max_length=1000)
    new: str = Field(max_length=1000)


class Password(BaseModel):
    password: str = Field(max_length=1000)


class Code(BaseModel):
    code: str = Field(max_length=64)


class PasswordAndCode(BaseModel):
    password: str = Field(max_length=1000)
    code: str = Field(max_length=64)


class NewUser(BaseModel):
    username: str = Field(max_length=200)
    password: str = Field(max_length=1000)
    admin: bool = False


class UserChange(BaseModel):
    admin: bool | None = None
    disabled: bool | None = None


class ViewedAdd(BaseModel):
    id: int


class ViewedImport(BaseModel):
    ids: list[int] = Field(max_length=100)


def mount(app: FastAPI, auth: Auth, settings: Settings) -> None:
    app.add_middleware(GuardMiddleware, auth=auth)
    router = APIRouter(prefix="/api")

    @app.exception_handler(AuthError)
    async def auth_error(_: Request, exc: AuthError):
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
        return JSONResponse({"detail": exc.message, "retry_after": exc.retry_after or None}, status_code=exc.status, headers=headers)

    def current(request: Request, admin: bool = False) -> dict:
        if not request.scope.get("lexicon_enabled"):
            raise AuthError(404, "Sign-in is turned off.")
        user = request.scope.get("lexicon_user")
        if user is None:
            raise AuthError(401, "Sign in to continue.")
        if admin and not user["is_admin"]:
            raise AuthError(403, "Only an admin can do that.")
        return user

    def secure_cookie(request: Request) -> bool:
        mode = settings.cookie_secure
        return mode == "true" or (mode == "auto" and request.url.scheme == "https")

    def signed_in(request: Request, row) -> JSONResponse:
        token = auth.new_session(row["id"], client_ip(request.scope), request.headers.get("user-agent", ""))
        response = JSONResponse({"ok": True, "user": public_user(row)})
        response.set_cookie(
            COOKIE, token, max_age=30 * 24 * 3600, httponly=True, samesite="lax", secure=secure_cookie(request), path="/"
        )
        return response

    # ------------------------------------------------------------------------------------- signing in

    @router.get("/auth/state")
    def state(request: Request):
        if not request.scope.get("lexicon_enabled"):
            return {"auth": False, "user": None}
        user = request.scope.get("lexicon_user")
        if user is None:
            return {"auth": True, "user": None}
        return {
            "auth": True,
            "user": {
                **public_user(user),
                "devices": auth.session_count(user["id"]),
                "recovery_left": auth.recovery_codes_left(user["id"]) if user["totp_on"] else 0,
            },
        }

    @router.post("/auth/login")
    def login(body: Login, request: Request):
        if not request.scope.get("lexicon_enabled"):
            raise AuthError(404, "Sign-in is turned off.")
        row, challenge = auth.start_login(body.username, body.password, client_ip(request.scope))
        if challenge:
            return {"needs_code": True, "challenge": challenge}
        return signed_in(request, row)

    @router.post("/auth/code")
    def code(body: CodeStep, request: Request):
        row = auth.finish_login(body.challenge, body.code, client_ip(request.scope))
        return signed_in(request, row)

    @router.post("/auth/logout")
    def logout(request: Request):
        token = request.cookies.get(COOKIE)
        if token:
            auth.revoke(token)
        response = JSONResponse({"ok": True})
        response.delete_cookie(COOKIE, path="/")
        return response

    @router.post("/auth/logout-others")
    def logout_others(request: Request):
        user = current(request)
        return {"signed_out": auth.revoke_all(user["id"], keep=user["session"])}

    @router.post("/auth/password")
    def change_password(body: ChangePassword, request: Request):
        user = current(request)
        auth.check_secret(user, body.current)
        auth.set_password(user["id"], body.new, keep_session=user["session"])  # every other device has to sign in again
        return {"ok": True}

    # ---------------------------------------------------------------------------------------- two-step

    @router.post("/auth/two-step/start")
    def two_step_start(body: Password, request: Request):
        import segno

        user = current(request)
        secret, uri = auth.begin_totp(user, body.password)
        code = segno.make(uri, error="m")
        width, height = code.symbol_size(scale=1, border=2)
        picture = code.svg_inline(scale=1, border=2, dark="#000000", light="#ffffff")
        # no fixed size: the page sets it, and the picture scales to fit
        picture = re.sub(r'<svg width="\d+" height="\d+"', f'<svg viewBox="0 0 {width} {height}"', picture, count=1)
        return {"secret": secret, "uri": uri, "qr": picture}

    @router.post("/auth/two-step/enable")
    def two_step_enable(body: Code, request: Request):
        user = current(request)
        return {"recovery_codes": auth.enable_totp(user, body.code)}

    @router.post("/auth/two-step/disable")
    def two_step_disable(body: PasswordAndCode, request: Request):
        user = current(request)
        auth.disable_totp(user, body.password, body.code)
        return {"ok": True}

    @router.post("/auth/two-step/codes")
    def two_step_codes(body: PasswordAndCode, request: Request):
        user = current(request)
        return {"recovery_codes": auth.new_codes(user, body.password, body.code)}

    # ------------------------------------------------------------------------------------------ users

    @router.get("/users")
    def users(request: Request):
        current(request, admin=True)
        return {"users": auth.users()}

    @router.post("/users", status_code=201)
    def add_user(body: NewUser, request: Request):
        current(request, admin=True)
        user_id = auth.create_user(body.username, body.password, admin=body.admin)
        return public_user(auth.user(user_id))

    @router.patch("/users/{user_id}")
    def change_user(user_id: int, body: UserChange, request: Request):
        me = current(request, admin=True)
        if user_id == me["id"]:
            raise AuthError(400, "Use another admin's account to change your own access.")
        auth.update_user(user_id, admin=body.admin, disabled=body.disabled)
        return {"ok": True}

    @router.post("/users/{user_id}/password")
    def reset_password(user_id: int, body: Password, request: Request):
        current(request, admin=True)
        if not auth.user(user_id):
            raise AuthError(404, "No such user.")
        auth.set_password(user_id, body.password)  # signs them out everywhere
        return {"ok": True}

    @router.post("/users/{user_id}/reset-two-step")
    def reset_two_step(user_id: int, request: Request):
        current(request, admin=True)
        if not auth.user(user_id):
            raise AuthError(404, "No such user.")
        auth.reset_totp(user_id)
        auth.revoke_all(user_id)
        return {"ok": True}

    @router.delete("/users/{user_id}")
    def remove_user(user_id: int, request: Request):
        me = current(request, admin=True)
        if user_id == me["id"]:
            raise AuthError(400, "You can't remove your own account. Ask another admin.")
        auth.delete_user(user_id)
        return {"ok": True}

    # ------------------------------------------------------------------------------ Recently viewed

    @router.get("/me/viewed")
    def viewed(request: Request):
        if not request.scope.get("lexicon_enabled"):
            return {"synced": False, "ids": []}  # no accounts: the page keeps its own list in the browser
        user = current(request)
        return {"synced": True, "ids": auth.viewed_ids(user["id"])}

    @router.post("/me/viewed")
    def viewed_add(body: ViewedAdd, request: Request):
        user = current(request)
        auth.add_viewed(user["id"], body.id)
        return {"ok": True}

    @router.post("/me/viewed/import")
    def viewed_import(body: ViewedImport, request: Request):
        user = current(request)
        return {"added": auth.import_viewed(user["id"], body.ids)}

    @router.delete("/me/viewed")
    def viewed_clear(request: Request):
        user = current(request)
        auth.clear_viewed(user["id"])
        return {"ok": True}

    app.include_router(router)
