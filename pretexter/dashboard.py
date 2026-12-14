"""Attacker's-eye dashboard (upgrade B): login, call list, live event stream, static page.

Off unless PRETEXTER_DASHBOARD_TOKEN is set (at least 24 characters; in AWS it comes from
SSM). Open /dashboard?key=<token> once: the server swaps the key for an HttpOnly, Secure,
SameSite=Strict cookie scoped to /dashboard and redirects, so the key leaves the address bar.
The cookie holds an HMAC of the token, never the token itself; rotating the token logs
everyone out. Behind CloudFront every request must also carry the origin header.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import logging
import os
from collections.abc import AsyncIterator, Callable
from importlib import resources

from fastapi import FastAPI, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse

from relay_core import security

from .call_me import CallLimiter, CallMeConfig, CallMeError, mask, place_call
from .live import LiveHub

log = logging.getLogger(__name__)

TOKEN_ENV = "PRETEXTER_DASHBOARD_TOKEN"  # noqa: S105 (env var name, not a secret)
MIN_TOKEN_LEN = 24
COOKIE = "pretexter_dash"
COOKIE_MAX_AGE = 12 * 3600
PREFIX = "/dashboard"
HEARTBEAT_S = 15.0  # well under CloudFront's 60 s origin read timeout
ORIGIN_HEADER = "x-origin-verify"

CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
_STATIC = {"app.js": "text/javascript", "app.css": "text/css", "team.js": "text/javascript"}


def token_from_env() -> str | None:
    token = os.environ.get(TOKEN_ENV, "").strip()
    if not token:
        return None
    if len(token) < MIN_TOKEN_LEN:
        raise ValueError(f"{TOKEN_ENV} must be at least {MIN_TOKEN_LEN} characters")
    return token


def _session_value(token: str) -> str:
    return hmac.new(token.encode(), b"pretexter-dashboard-v1", hashlib.sha256).hexdigest()


def _asset(name: str) -> str:
    return resources.files("pretexter.web").joinpath(name).read_text(encoding="utf-8")


def mount(
    app: FastAPI,
    hub: LiveHub,
    token: str | None,
    origin_secret: str | None = None,
    heartbeat_s: float = HEARTBEAT_S,
    team: Callable[[], list] | None = None,
    call_me: CallMeConfig | None = None,
    limiter: CallLimiter | None = None,
    twilio_client=None,
) -> None:
    """Adds the dashboard routes. With no token, every dashboard path is a 404."""
    expected = _session_value(token) if token else None

    def _origin_ok(request: Request) -> bool:
        return security.origin_secret_ok(origin_secret, request.headers.get(ORIGIN_HEADER))

    def _authed(request: Request) -> bool:
        got = request.cookies.get(COOKIE, "")
        return expected is not None and hmac.compare_digest(got, expected)

    def _deny(request: Request) -> Response | None:
        if expected is None:
            return Response(status_code=404)
        if not _origin_ok(request):
            return Response(status_code=403)
        if not _authed(request):
            return JSONResponse({"error": "sign in at /dashboard?key=..."}, status_code=401)
        return None

    def _secure_headers(resp: Response) -> Response:
        resp.headers["Cache-Control"] = "no-store"
        resp.headers["Content-Security-Policy"] = CSP
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp

    @app.get(PREFIX)
    async def page(request: Request, key: str | None = None) -> Response:
        if expected is None:
            return Response(status_code=404)
        if not _origin_ok(request):
            return Response(status_code=403)
        if key is not None:
            if token and hmac.compare_digest(key.encode(), token.encode()):
                resp = RedirectResponse(PREFIX, status_code=303)
                resp.set_cookie(
                    COOKIE,
                    expected,
                    max_age=COOKIE_MAX_AGE,
                    path=PREFIX,
                    secure=True,
                    httponly=True,
                    samesite="strict",
                )
                return _secure_headers(resp)
            log.warning("dashboard: bad key")
            return _secure_headers(HTMLResponse(_asset("denied.html"), status_code=401))
        if not _authed(request):
            return _secure_headers(HTMLResponse(_asset("denied.html"), status_code=401))
        return _secure_headers(HTMLResponse(_asset("index.html")))

    @app.get(PREFIX + "/team")
    async def team_page(request: Request) -> Response:
        if expected is None or team is None:
            return Response(status_code=404)
        if not _origin_ok(request):
            return Response(status_code=403)
        if not _authed(request):
            return _secure_headers(HTMLResponse(_asset("denied.html"), status_code=401))
        return _secure_headers(HTMLResponse(_asset("team.html")))

    @app.get(PREFIX + "/api/team")
    async def team_api(request: Request) -> Response:
        if (denied := _deny(request)) is not None:
            return denied
        if team is None:
            return Response(status_code=404)
        rows = await asyncio.to_thread(team)
        body = {"trainees": [r.model_dump(mode="json") for r in rows]}
        return _secure_headers(JSONResponse(body))

    limiter = limiter or CallLimiter()

    def _same_origin(request: Request) -> bool:
        # The cookie is SameSite=Strict already; this also blocks a cross-site form POST if a
        # browser ignores that. JSON content type forces a CORS preflight we never answer.
        site = request.headers.get("sec-fetch-site")
        if site is not None and site != "same-origin":
            return False
        return request.headers.get("content-type", "").startswith("application/json")

    @app.get(PREFIX + "/api/call-me")
    async def call_me_options(request: Request) -> Response:
        if (denied := _deny(request)) is not None:
            return denied
        numbers = call_me.slots() if call_me else []
        return _secure_headers(JSONResponse({"enabled": bool(call_me), "numbers": numbers}))

    @app.post(PREFIX + "/api/call-me")
    async def call_me_now(request: Request) -> Response:
        if (denied := _deny(request)) is not None:
            return denied
        if call_me is None:
            return Response(status_code=404)
        if not _same_origin(request):
            return Response(status_code=403)
        try:
            body = await request.json()
            to = call_me.number_for_slot(int(body.get("slot")))
        except (ValueError, TypeError, AttributeError, CallMeError):
            return _secure_headers(JSONResponse({"error": "pick a number"}, status_code=400))
        wait = limiter.try_acquire()
        if wait:
            msg = f"one call at a time: try again in {int(wait) + 1} s"
            resp = JSONResponse({"error": msg}, status_code=429)
            resp.headers["Retry-After"] = str(int(wait) + 1)
            return _secure_headers(resp)
        try:
            sid = await asyncio.to_thread(place_call, call_me, to, twilio_client)
        except Exception:
            log.exception("call-me: Twilio rejected the call to %s", mask(to))
            return _secure_headers(JSONResponse({"error": "Twilio said no"}, status_code=502))
        log.info("call-me: ringing %s, CallSid %s", mask(to), sid)
        return _secure_headers(JSONResponse({"status": "ringing", "to": mask(to)}, status_code=202))

    @app.get(PREFIX + "/static/{name}")
    async def static(name: str, request: Request) -> Response:
        if (denied := _deny(request)) is not None:
            return denied
        if name not in _STATIC:
            return Response(status_code=404)
        return _secure_headers(Response(_asset(name), media_type=_STATIC[name]))

    @app.get(PREFIX + "/api/calls")
    async def calls(request: Request) -> Response:
        if (denied := _deny(request)) is not None:
            return denied
        return _secure_headers(JSONResponse({"calls": hub.calls()}))

    @app.get(PREFIX + "/api/calls/{fid}/events")
    async def events(fid: str, request: Request) -> Response:
        if (denied := _deny(request)) is not None:
            return denied
        if not hub.exists(fid):
            return Response(status_code=404)
        try:
            after = int(request.headers.get("last-event-id") or 0)
        except ValueError:
            after = 0

        async def stream() -> AsyncIterator[bytes]:
            yield b"retry: 3000\n\n"
            it = hub.follow(fid, after).__aiter__()
            nxt: asyncio.Task | None = None
            try:
                while True:
                    nxt = nxt or asyncio.ensure_future(it.__anext__())
                    done, _ = await asyncio.wait({nxt}, timeout=heartbeat_s)
                    if not done:
                        yield b": keep-alive\n\n"
                        continue
                    try:
                        event = nxt.result()
                    except StopAsyncIteration:
                        yield b"event: end\ndata: {}\n\n"
                        return
                    nxt = None
                    body = json.dumps(event, separators=(",", ":"))
                    yield f"id: {event['seq']}\ndata: {body}\n\n".encode()
            finally:
                if nxt is not None and not nxt.done():
                    nxt.cancel()
                    with contextlib.suppress(BaseException):
                        await nxt
                with contextlib.suppress(Exception):
                    await it.aclose()

        resp = StreamingResponse(stream(), media_type="text/event-stream")
        resp.headers["Cache-Control"] = "no-cache, no-transform"
        resp.headers["X-Accel-Buffering"] = "no"
        return resp
