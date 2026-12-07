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
