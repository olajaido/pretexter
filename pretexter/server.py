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

from . import dashboard
from .call_me import CallMeConfig
from .campaign import CampaignService, CampaignStore, load_campaigns, store_from_env
from .engine import CallSession
from .live import LiveHub
from .llm import LLM
from .memory import TraineeMemory, memory_from_env
from .scenario import ScenarioError, load_registry
from .scoring import policy_by_id
from .voice import CAMPAIGN_CONTINUE, CAMPAIGN_PREFIX, MenuItem, PretexterCall

log = logging.getLogger(__name__)

# Abuse control S2: callers can only choose among packs loaded on the server, never send one.
# PRETEXTER_SCENARIO fixes the scenario (no menu); unset, callers pick from a keypad menu.
SCENARIO_ENV = "PRETEXTER_SCENARIO"
DEFAULT_DIFFICULTY = int(os.environ.get("PRETEXTER_DIFFICULTY", "2"))


def difficulty_from(setup: dict[str, Any]) -> int:
    """Difficulty may come from a TwiML <Parameter> we set; anything odd falls back."""
    raw = (setup.get("customParameters") or {}).get("difficulty")
    try:
        level = int(raw) if raw is not None else DEFAULT_DIFFICULTY
    except (TypeError, ValueError):
        level = DEFAULT_DIFFICULTY
    return level if level in (1, 2, 3) else DEFAULT_DIFFICULTY


def turn_detection_attrs() -> dict[str, str]:
    """Twilio turn detection (Nov 2026), off unless PRETEXTER_TURN_DETECTION=true.

    Phone callers pause mid-sentence; without it Conversation Relay often ends their turn
    early, so Mark answers half a sentence and the rest arrives as a barge-in (live calls
    3 and 4: several "barge-in after 0 ms" per call). Opt-in until tested on a real call.
    """
    if os.environ.get("PRETEXTER_TURN_DETECTION", "").lower() not in ("1", "true", "yes"):
        return {}
    attrs = {"turnDetection": "true"}
    min_silence = os.environ.get("PRETEXTER_TURN_MIN_SILENCE")
    timeout = os.environ.get("PRETEXTER_SPEECH_TIMEOUT")
    if min_silence is not None:
        if not (min_silence.isdigit() and 100 <= int(min_silence) <= 2000):
            raise ValueError("PRETEXTER_TURN_MIN_SILENCE must be 100 to 2000 (ms)")
        attrs["turnMinSilence"] = min_silence
    if timeout is not None:
        if timeout != "auto" and not (timeout.isdigit() and 600 <= int(timeout) <= 5000):
            raise ValueError("PRETEXTER_SPEECH_TIMEOUT must be auto or 600 to 5000 (ms)")
        if timeout != "auto" and int(timeout) < int(min_silence or 300) + 300:
            raise ValueError("PRETEXTER_SPEECH_TIMEOUT must be at least turn min silence + 300")
        attrs["speechTimeout"] = timeout
    return attrs


def mark_relay_options() -> dict[str, Any]:
    opts: dict[str, Any] = {"language": os.environ.get("PRETEXTER_TTS_LANGUAGE", "en-GB")}
    if extra := turn_detection_attrs():
        opts["extra"] = extra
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
    scenario_key: str | None = None,
    campaign_store: CampaignStore | None = None,
    dashboard_token: str | None = None,
    trainee_memory: TraineeMemory | None = None,
) -> FastAPI:
    """`scenario_key` (or $PRETEXTER_SCENARIO) fixes the scenario; otherwise callers get a
    menu of every loaded pack. Packs and their scoring policies are validated here, at
    start-up, so a bad custom pack stops the server rather than a call."""
    _configure_logging()
    shared_llm = llm or LLM()
    registry = load_registry()
    for s in registry.values():
        policy_by_id(s.scoring_policy)
    fixed = scenario_key or os.environ.get(SCENARIO_ENV)
    if fixed and fixed not in registry:
        raise ScenarioError(SCENARIO_ENV, [f"unknown scenario '{fixed}'"])
    listed = [s for s in registry.values() if s.listed]
    packs = load_campaigns()
    campaigns = (
        CampaignService(packs, registry, campaign_store or store_from_env()) if packs else None
    )
    items = [MenuItem(s.key, s.menu_label) for s in listed]
    items += [MenuItem(CAMPAIGN_PREFIX + c.key, c.menu_label) for c in packs.values()]
    if packs:
        items.append(MenuItem(CAMPAIGN_CONTINUE, "continue a campaign, with your code"))
    menu = () if fixed or len(items) == 1 else tuple(items)
    default_key = fixed or listed[0].key
    log.info("scenarios: %s (%s)", ", ".join(registry), f"fixed {fixed}" if fixed else "menu")
    log.info("campaigns: %s", ", ".join(packs) or "none")
    log.info("turn detection: %s", turn_detection_attrs() or "off (Twilio default endpointing)")

    def make_session(setup: dict[str, Any], key: str | None) -> CallSession:
        return CallSession(registry[key or default_key], difficulty_from(setup), llm=shared_llm)

    if settings is None:
        settings = RelaySettings(relay_options=mark_relay_options())
    # Upgrade B: the attacker's-eye dashboard, only when a token is configured.
    token = dashboard.token_from_env() if dashboard_token is None else dashboard_token or None
    hub = LiveHub() if token else None
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    memory = trainee_memory if trainee_memory is not None else memory_from_env()
    log.info("trainee memory: %s", "on" if memory else "off (no PRETEXTER_TRAINEE_SALT)")
    call_me_cfg = CallMeConfig.optional_from_env() if token else None
    dashboard.mount(
        app,
        hub or LiveHub(),
        token,
        settings.origin_verify_secret,
        team=memory.roster if memory else None,
        call_me=call_me_cfg,
    )
    app.state.live_hub = hub
    n_allowed = len(call_me_cfg.allowlist) if call_me_cfg else 0
    log.info("call-me button: %s", f"on, {n_allowed} numbers" if call_me_cfg else "off")
    log.info("dashboard: %s", "on at /dashboard" if token else "off (no PRETEXTER_DASHBOARD_TOKEN)")

    def factory(call: RelayCall) -> PretexterCall:
        return PretexterCall(
            call,
            make_session=make_session,
            menu=menu,
            campaigns=campaigns,
            live=hub,
            memory=memory,
            **(handler_kwargs or {}),
        )

    return create_app(factory, settings, app=app)
