"""Outbound trigger: allow-list, validation, and the request sent to Twilio (no network)."""

import json

import pytest
from fastapi.testclient import TestClient
from twilio.request_validator import RequestValidator

from pretexter.call_me import MAX_CALL_SECONDS, CallMeConfig, CallMeError, place_call
from pretexter.server import create
from relay_core import RelaySettings

ALLOWED = "+447700900123"


def cfg(**kw):
    base = dict(
        account_sid="ACtest",
        api_key_sid="SKtest",
        api_key_secret="not-a-secret",  # noqa: S106 - test value
        from_number="+18773062981",
        public_base_url="https://example.trycloudflare.com",
        allowlist=frozenset({ALLOWED}),
    )
    base.update(kw)
    return CallMeConfig(**base)


class FakeCalls:
    def __init__(self):
        self.kwargs = None

    def create(self, **kwargs):
        self.kwargs = kwargs
        return type("Call", (), {"sid": "CA999"})()


class FakeClient:
    def __init__(self):
        self.calls = FakeCalls()


def test_places_call_to_allowlisted_number_with_twiml_url_and_time_limit():
    client = FakeClient()
    assert place_call(cfg(), "+44 7700 900123", client=client) == "CA999"
    k = client.calls.kwargs
    assert k["to"] == ALLOWED and k["from_"] == "+18773062981"
    assert k["url"] == "https://example.trycloudflare.com/twiml" and k["method"] == "POST"
    assert k["time_limit"] == MAX_CALL_SECONDS


def test_refuses_numbers_not_on_the_allowlist():
    client = FakeClient()
    with pytest.raises(CallMeError, match="not on PRETEXTER_CALL_ALLOWLIST"):
        place_call(cfg(), "+447700900999", client=client)
    assert client.calls.kwargs is None


def test_refuses_bad_numbers_and_plain_http():
    with pytest.raises(CallMeError):
        place_call(cfg(), "07700900123", client=FakeClient())
    with pytest.raises(CallMeError, match="https"):
        place_call(cfg(public_base_url="http://x.example"), ALLOWED, client=FakeClient())


def test_outbound_api_webhook_passes_signature_check():
    """Twilio fetches /twiml for an API-created call with Direction=outbound-api; the
    signature is the account auth token over the same URL and params as inbound."""
    token = "test-auth-token"  # noqa: S105 - test value
    settings = RelaySettings(
        public_base_url="https://example.trycloudflare.com",
        twilio_auth_token=token,
        origin_verify_secret=None,
        validate_signatures=True,
        silence_timeout_s=None,
    )
    form = {
        "CallSid": "CA999",
        "AccountSid": "ACtest",
        "From": "+18773062981",
        "To": ALLOWED,
        "Direction": "outbound-api",
        "CallStatus": "in-progress",
    }
    sig = RequestValidator(token).compute_signature("https://example.trycloudflare.com/twiml", form)
    with TestClient(create(settings, llm=object())) as client:
        r = client.post("/twiml", data=form, headers={"X-Twilio-Signature": sig})
    assert r.status_code == 200
    assert "<ConversationRelay" in r.text
    assert json.dumps("wss://example.trycloudflare.com/relay")[1:-1] in r.text


# -- dashboard "Call me" button ----------------------------------------------------------


def _dash(call_me=None, limiter=None, client=None):
    from fastapi import FastAPI

    from pretexter import dashboard
    from pretexter.live import LiveHub

    app = FastAPI()
    dashboard.mount(
        app, LiveHub(), "t" * 32, None, call_me=call_me, limiter=limiter, twilio_client=client
    )
    tc = TestClient(app, base_url="https://testserver")
    assert tc.get("/dashboard?key=" + "t" * 32, follow_redirects=False).status_code == 303
    return tc


JSON_SAME_SITE = {"content-type": "application/json", "sec-fetch-site": "same-origin"}


def test_button_lists_only_masked_numbers_and_rings_by_slot():
    from pretexter.call_me import CallLimiter

    two = cfg(allowlist=frozenset({ALLOWED, "+15555550100"}))
    fake = FakeClient()
    tc = _dash(two, CallLimiter(), fake)
    opts = tc.get("/dashboard/api/call-me").json()
    assert opts["enabled"] is True
    assert all(n.startswith("*") for n in opts["numbers"])
    assert ALLOWED not in json.dumps(opts)  # never the full number
    slot = next(i for i, n in enumerate(opts["numbers"]) if n.endswith("123"))
    r = tc.post("/dashboard/api/call-me", json={"slot": slot}, headers=JSON_SAME_SITE)
    assert r.status_code == 202 and r.json()["to"].endswith("123")
    assert fake.calls.kwargs["to"] == ALLOWED


def test_button_is_rate_limited_and_rejects_cross_site_and_bad_slots():
    from pretexter.call_me import CallLimiter

    t = [1000.0]
    fake = FakeClient()
    tc = _dash(cfg(), CallLimiter(min_gap_s=60, per_hour=2, clock=lambda: t[0]), fake)
    url = "/dashboard/api/call-me"
    assert tc.post(url, json={"slot": 9}, headers=JSON_SAME_SITE).status_code == 400
    cross = {"content-type": "application/json", "sec-fetch-site": "cross-site"}
    assert tc.post(url, json={"slot": 0}, headers=cross).status_code == 403
    form = {"content-type": "application/x-www-form-urlencoded"}
    assert tc.post(url, content="slot=0", headers=form).status_code == 403
    assert fake.calls.kwargs is None
    assert tc.post(url, json={"slot": 0}, headers=JSON_SAME_SITE).status_code == 202
    r = tc.post(url, json={"slot": 0}, headers=JSON_SAME_SITE)
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0
    t[0] += 61
    assert tc.post(url, json={"slot": 0}, headers=JSON_SAME_SITE).status_code == 202
    t[0] += 61
    assert tc.post(url, json={"slot": 0}, headers=JSON_SAME_SITE).status_code == 429  # hourly cap


def test_button_needs_sign_in_and_is_off_without_an_api_key(monkeypatch):
    from fastapi import FastAPI

    from pretexter import dashboard
    from pretexter.live import LiveHub

    app = FastAPI()
    dashboard.mount(app, LiveHub(), "t" * 32, None, call_me=cfg())
    anon = TestClient(app, base_url="https://testserver")
    assert anon.post("/dashboard/api/call-me", json={"slot": 0}).status_code == 401
    off = _dash(None)
    assert off.get("/dashboard/api/call-me").json() == {"enabled": False, "numbers": []}
    assert off.post("/dashboard/api/call-me", json={"slot": 0}).status_code == 404
    monkeypatch.delenv("TWILIO_API_KEY_SECRET", raising=False)
    assert CallMeConfig.optional_from_env() is None


def test_twilio_failure_is_a_502_without_details():
    class Boom:
        class calls:  # noqa: N801
            @staticmethod
            def create(**_):
                raise RuntimeError("AC... auth details")

    tc = _dash(cfg(), None, Boom())
    r = tc.post("/dashboard/api/call-me", json={"slot": 0}, headers=JSON_SAME_SITE)
    assert r.status_code == 502 and "AC" not in r.text
