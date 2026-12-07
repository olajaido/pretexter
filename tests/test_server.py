"""End to end through the vendored relay core: a fake Twilio over a real WebSocket.

No network, no Twilio account: Starlette's TestClient drives the ASGI app in-process.
"""

import json

from fastapi.testclient import TestClient
from twilio.request_validator import RequestValidator

from pretexter.engine import CoachNotes, TurnAnalysis
from pretexter.llm import StreamResult
from pretexter.scenario import FINANCE_DIRECTOR
from pretexter.server import create, difficulty_from
from pretexter.state import Move
from relay_core import RelaySettings

FAST = {"speech_chars_per_s": 1e9, "speech_pad_s": 0, "call_log_dir": None}
TOKEN = "test-auth-token"  # noqa: S105 - a fake token for the signature test only


class FakeLLM:
    def __init__(self):
        self.replies = ["Look, the board call is in ten minutes, can you just do it?"]

    def stream_reply(self, *, on_text=None, **_):
        text = self.replies.pop(0)
        if on_text:
            on_text(text)
        return StreamResult(text, [{"type": "text", "text": text}], "end_turn", 1.0, 2.0)

    def parse(self, *, schema, **_):
        if schema is TurnAnalysis:
            return TurnAnalysis(moves=[Move.NEUTRAL], evidence="x"), 1.0
        return CoachNotes(
            headline="h",
            controls_followed=[],
            mistakes=[],
            red_flags_spotted=[],
            red_flags_missed=[],
            attacker_tactics_seen=[],
            one_thing_to_practise="p",
            spoken_debrief="s",
        ), 1.0


def settings(**kw):
    base = dict(
        public_base_url="https://example.cloudfront.net",
        twilio_auth_token=TOKEN,
        origin_verify_secret=None,
        validate_signatures=False,
        silence_timeout_s=None,
    )
    base.update(kw)
    return RelaySettings(**base)


def recv_until(ws, pred, limit=20):
    for _ in range(limit):
        msg = json.loads(ws.receive_text())
        if pred(msg):
            return msg
    raise AssertionError("expected message not received")


def test_call_over_websocket_opener_then_streamed_reply():
    app = create(settings(), llm=FakeLLM(), handler_kwargs=FAST)
    with TestClient(app) as client, client.websocket_connect("/relay") as ws:
        ws.send_text(json.dumps({"type": "setup", "callSid": "CA123", "from": "+15550100"}))
        opener = recv_until(ws, lambda m: m["type"] == "text")
        assert opener["token"] == FINANCE_DIRECTOR.opening_line and opener["last"] is True
        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": "Hi Mark, what's up?"}))
        tokens = []
        msg = recv_until(ws, lambda m: m["type"] == "text")
        while not msg["last"]:
            tokens.append(msg["token"])
            msg = recv_until(ws, lambda m: m["type"] == "text")
        assert "board call" in "".join(tokens)


def test_stop_phrase_over_websocket_ends_the_call():
    app = create(settings(), llm=FakeLLM(), handler_kwargs=FAST)
    with TestClient(app) as client, client.websocket_connect("/relay") as ws:
        ws.send_text(json.dumps({"type": "setup", "callSid": "CA124"}))
        recv_until(ws, lambda m: m["type"] == "text")
        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": "end simulation"}))
        end = recv_until(ws, lambda m: m["type"] == "end")
        assert json.loads(end["handoffData"])["outcome"] == "stopped"


def test_twiml_webhook_rejects_unsigned_and_accepts_signed():
    app = create(settings(validate_signatures=True), llm=FakeLLM())
    form = {"CallSid": "CA125", "From": "+15550100"}
    url = "https://example.cloudfront.net/twiml"
    with TestClient(app) as client:
        assert client.post("/twiml", data=form).status_code == 403
        sig = RequestValidator(TOKEN).compute_signature(url, form)
        r = client.post("/twiml", data=form, headers={"X-Twilio-Signature": sig})
        assert r.status_code == 200
        assert "wss://example.cloudfront.net/relay" in r.text


def test_difficulty_parameter_is_validated():
    assert difficulty_from({"customParameters": {"difficulty": "3"}}) == 3
    assert difficulty_from({"customParameters": {"difficulty": "9"}}) == 2
    assert difficulty_from({"customParameters": {"difficulty": "x"}}) == 2
    assert difficulty_from({}) == 2
