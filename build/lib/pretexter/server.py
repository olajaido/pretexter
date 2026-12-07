"""ASGI app: the vendored relay core with Pretexter's call handler plugged in.

Run locally (signatures off only for local tests, never when Twilio can reach it):
    VALIDATE_TWILIO_SIGNATURES=false uvicorn --factory pretexter.server:create --port 8080
Behind a tunnel or CloudFront, set PUBLIC_BASE_URL and TWILIO_AUTH_TOKEN and keep
signature validation on.
"""

from __future__ import annotations

import logging
import os
from typing import Any

from fastapi import FastAPI

from relay_core import RelayCall, RelaySettings, create_app

from .engine import CallSession
from .llm import LLM
from .scenario import SCENARIOS
from .voice import PretexterCall

log = logging.getLogger(__name__)

# The scenario is fixed server-side (abuse control S2): nothing a caller sends picks it.
SCENARIO_KEY = os.environ.get("PRETEXTER_SCENARIO", "finance-director-mfa")
DEFAULT_DIFFICULTY = int(os.environ.get("PRETEXTER_DIFFICULTY", "2"))


def difficulty_from(setup: dict[str, Any]) -> int:
    """Difficulty may come from a TwiML <Parameter> we set; anything odd falls back."""
    raw = (setup.get("customParameters") or {}).get("difficulty")
    try:
        level = int(raw) if raw is not None else DEFAULT_DIFFICULTY
    except (TypeError, ValueError):
        level = DEFAULT_DIFFICULTY
    return level if level in (1, 2, 3) else DEFAULT_DIFFICULTY


def mark_relay_options() -> dict[str, Any]:
    opts: dict[str, Any] = {"language": os.environ.get("PRETEXTER_TTS_LANGUAGE", "en-GB")}
    if provider := os.environ.get("PRETEXTER_MARK_TTS_PROVIDER"):
        opts["tts_provider"] = provider
    if voice := os.environ.get("PRETEXTER_MARK_VOICE"):
        opts["voice"] = voice
    return opts


def _configure_logging() -> None:
    # uvicorn only configures its own loggers; without this, turn and outcome logs vanish.
    for name in ("pretexter", "relay_core"):
        lg = logging.getLogger(name)
        if not lg.handlers:
            h = logging.StreamHandler()
            h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
            lg.addHandler(h)
            lg.setLevel(os.environ.get("PRETEXTER_LOG_LEVEL", "INFO"))
            lg.propagate = False


def create(
    settings: RelaySettings | None = None,
    llm: LLM | None = None,
    handler_kwargs: dict[str, Any] | None = None,
) -> FastAPI:
    _configure_logging()
    shared_llm = llm or LLM()
    scenario = SCENARIOS[SCENARIO_KEY]

    def make_session(setup: dict[str, Any]) -> CallSession:
        return CallSession(scenario, difficulty_from(setup), llm=shared_llm)

    def factory(call: RelayCall) -> PretexterCall:
        return PretexterCall(call, make_session=make_session, **(handler_kwargs or {}))

    if settings is None:
        settings = RelaySettings(relay_options=mark_relay_options())
    return create_app(factory, settings)
