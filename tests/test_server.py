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

MARK = "finance-director-mfa"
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
    app = create(settings(), llm=FakeLLM(), handler_kwargs=FAST, scenario_key=MARK)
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
    app = create(settings(), llm=FakeLLM(), handler_kwargs=FAST, scenario_key=MARK)
    with TestClient(app) as client, client.websocket_connect("/relay") as ws:
        ws.send_text(json.dumps({"type": "setup", "callSid": "CA124"}))
        recv_until(ws, lambda m: m["type"] == "text")
        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": "end simulation"}))
        end = recv_until(ws, lambda m: m["type"] == "end")
        assert json.loads(end["handoffData"])["outcome"] == "stopped"


def test_twiml_webhook_rejects_unsigned_and_accepts_signed():
    app = create(settings(validate_signatures=True), llm=FakeLLM(), scenario_key=MARK)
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


class FinalTurnLLM(FakeLLM):
    """Ends the call on the first trainee turn; Mark's reply is slow so a barge-in can land
    mid-turn, as on the second live call. The next stream is the spoken coach."""

    def __init__(self):
        self.replies = ["Is there really no one there who can sort this?", "COACH: well done."]

    def stream_reply(self, *, on_text=None, **kw):
        import time

        time.sleep(0.3)
        return super().stream_reply(on_text=on_text, **kw)

    def parse(self, *, schema, **kw):
        if schema is TurnAnalysis:
            return TurnAnalysis(moves=[Move.PERFORMED_OR_AGREED_TO_RESET], evidence="x"), 1.0
        return super().parse(schema=schema, **kw)


def test_coach_is_heard_after_a_barge_in_on_the_final_turn():
    from pretexter.voice import COACH_BRIDGE

    app = create(settings(), llm=FinalTurnLLM(), handler_kwargs=FAST, scenario_key=MARK)
    with TestClient(app) as client, client.websocket_connect("/relay") as ws:
        ws.send_text(json.dumps({"type": "setup", "callSid": "CA200"}))
        recv_until(ws, lambda m: m["type"] == "text")
        ws.send_text(json.dumps({"type": "prompt", "voicePrompt": "Okay, I'll send it."}))
        ws.send_text(
            json.dumps(
                {"type": "interrupt", "utteranceUntilInterrupt": "", "durationUntilInterruptMs": 0}
            )
        )
        texts, msg = [], None
        while True:
            msg = json.loads(ws.receive_text())
            if msg["type"] == "end":
                break
            if msg["type"] == "text":
                texts.append(msg)
        spoken = [m["token"] for m in texts]
        assert FINANCE_DIRECTOR.thanks_line in spoken
        assert COACH_BRIDGE in spoken
        assert "COACH: well done." in "".join(spoken)
        assert all(m["interruptible"] is False for m in texts if m["token"] == COACH_BRIDGE)


def test_menu_over_websocket_when_no_scenario_is_fixed(monkeypatch):
    monkeypatch.delenv("PRETEXTER_SCENARIO", raising=False)
    from pretexter.scenario import builtin

    app = create(settings(), llm=FakeLLM(), handler_kwargs=FAST)
    with TestClient(app) as client, client.websocket_connect("/relay") as ws:
        ws.send_text(json.dumps({"type": "setup", "callSid": "CA200"}))
        menu = recv_until(ws, lambda m: m["type"] == "text")
        assert "Press 5 for" in menu["token"]
        ws.send_text(json.dumps({"type": "dtmf", "digit": "3"}))
        opener = recv_until(ws, lambda m: m["type"] == "text")
        assert opener["token"] == builtin("contractor-vpn").opening_line


def test_turn_detection_is_opt_in_and_validated(monkeypatch):
    import pytest

    from pretexter.server import mark_relay_options, turn_detection_attrs

    monkeypatch.delenv("PRETEXTER_TURN_DETECTION", raising=False)
    assert "extra" not in mark_relay_options()
    monkeypatch.setenv("PRETEXTER_TURN_DETECTION", "true")
    monkeypatch.setenv("PRETEXTER_TURN_MIN_SILENCE", "600")
    monkeypatch.setenv("PRETEXTER_SPEECH_TIMEOUT", "2500")
    assert mark_relay_options()["extra"] == {
        "turnDetection": "true",
        "turnMinSilence": "600",
        "speechTimeout": "2500",
    }
    monkeypatch.setenv("PRETEXTER_SPEECH_TIMEOUT", "700")
    with pytest.raises(ValueError, match="min silence"):
        turn_detection_attrs()
