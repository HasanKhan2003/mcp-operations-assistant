"""Optional password for the whole site, for when the host is deployed on the internet.

When ACCESS_PASSWORD is set, every page, API route and the log WebSocket require a cookie that is
only given after the password is entered on /login. When it is not set (the default, for running
on your own computer) nothing changes.

Why it matters once deployed: without it, anyone with the link could spend the owner's LLM quota
and approve changes to the data.

The cookie holds an HMAC of a fixed text keyed with the password, not the password itself.
/api/health stays open so the hosting platform can check the app is up.
"""

from __future__ import annotations

import hashlib
import hmac
from html import escape
from urllib.parse import parse_qs

from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

COOKIE = "hr_access"
OPEN_PATHS = {"/login", "/api/health"}
MAX_AGE = 7 * 24 * 3600

LOGIN_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign in · HR Records Assistant</title>
<style>
 body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#f4f5f7;
      font:14px/1.5 "Segoe UI",system-ui,sans-serif;color:#1d2433}}
 form{{background:#fff;border:1px solid #e2e5ea;border-radius:10px;padding:28px;width:320px;
      box-shadow:0 4px 16px rgba(20,30,50,.06)}}
 h1{{font-size:17px;margin:0 0 4px}} p{{color:#5d6779;margin:0 0 18px}}
 input{{width:100%;box-sizing:border-box;padding:9px 11px;border:1px solid #e2e5ea;border-radius:8px;font:inherit}}
 button{{margin-top:12px;width:100%;padding:9px;border:0;border-radius:8px;background:#2f5fd0;color:#fff;
        font:inherit;font-weight:600;cursor:pointer}}
 .err{{color:#c0392b;margin-top:10px}}
</style></head>
<body><form method="post" action="/login">
 <h1>HR Records Assistant</h1><p>This demo is password protected.</p>
 <input type="password" name="password" placeholder="Password" autofocus aria-label="Password">
 <button type="submit">Sign in</button>{error}
</form></body></html>"""


def _token(password: str) -> str:
    return hmac.new(password.encode(), b"hr-access-v1", hashlib.sha256).hexdigest()


def protect(app: FastAPI, password: str) -> None:
    """Require the password for everything except OPEN_PATHS."""
    expected = _token(password)

    def allowed(cookie: str | None) -> bool:
        return cookie is not None and hmac.compare_digest(cookie, expected)

    @app.middleware("http")
    async def require_login(request: Request, call_next):
        if request.url.path in OPEN_PATHS or allowed(request.cookies.get(COOKIE)):
            return await call_next(request)
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": "Sign in at /login first."}, status_code=401)
        return RedirectResponse("/login", status_code=303)

    @app.get("/login", include_in_schema=False)
    async def login_page() -> HTMLResponse:
        return HTMLResponse(LOGIN_PAGE.format(error=""))

    @app.post("/login", include_in_schema=False)
    async def login(request: Request):
        form = parse_qs((await request.body()).decode("utf-8", "replace"))
        given = (form.get("password") or [""])[0]
        if not hmac.compare_digest(_token(given), expected):
            error = f'<div class="err">{escape("Wrong password.")}</div>'
            return HTMLResponse(LOGIN_PAGE.format(error=error), status_code=401)
        response = RedirectResponse("/", status_code=303)
        secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
        response.set_cookie(COOKIE, expected, max_age=MAX_AGE, httponly=True, samesite="lax", secure=secure)
        return response

    app.state.ws_allowed = lambda ws: allowed(ws.cookies.get(COOKIE))


def websocket_allowed(app: FastAPI, ws: WebSocket) -> bool:
    check = getattr(app.state, "ws_allowed", None)
    return True if check is None else check(ws)
