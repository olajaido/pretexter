"""Upgrade B: live feed hub, dashboard auth and the events the call handler publishes."""

import asyncio
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_voice import SlowLLM, make_call

from pretexter import dashboard
from pretexter.live import LiveHub
from pretexter.state import Move

TOKEN = "t" * 32  # noqa: S105 - fake dashboard token
SECRET = "origin-secret"  # noqa: S105 - fake CloudFront origin header


def app_with(hub=None, token=TOKEN, origin=None, heartbeat_s=15.0):
    app = FastAPI()
    dashboard.mount(app, hub or LiveHub(), token, origin, heartbeat_s=heartbeat_s)
    return TestClient(app, base_url="https://testserver")


def signed_in(client, headers=None):
    r = client.get(f"/dashboard?key={TOKEN}", headers=headers, follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/dashboard"
    cookie = r.headers["set-cookie"]
    assert "HttpOnly" in cookie and "Secure" in cookie and "samesite=strict" in cookie.lower()
    assert TOKEN not in cookie  # the cookie is an HMAC, never the token
    return client


# -- hub ---------------------------------------------------------------------------------


def test_hub_replays_then_streams_and_stops_when_closed():
    async def go():
        hub = LiveHub()
        fid = hub.open()
        hub.publish(fid, "started", title="T", persona="P", role="help_desk", step=None)
        got = []

        async def reader():
            async for e in hub.follow(fid):
                got.append(e["kind"])

        task = asyncio.create_task(reader())
        await asyncio.sleep(0)
        hub.publish(fid, "turn", outcome="in_progress", stage="urgency")
        hub.publish(fid, "closed")
        await asyncio.wait_for(task, 1)
        assert got == ["started", "turn", "closed"]
        assert hub.calls()[0]["title"] == "T" and hub.calls()[0]["live"] is False

    asyncio.run(go())


def test_hub_resumes_after_last_event_id():
    async def go():
        hub = LiveHub()
        fid = hub.open()
        for i in range(3):
            hub.publish(fid, "turn", n=i)
        hub.publish(fid, "closed")
        return [e["seq"] async for e in hub.follow(fid, after=2)]

    assert asyncio.run(go()) == [3, 4]


def test_hub_keeps_a_bounded_number_of_calls_and_expires_old_ones():
    now = [1000.0]
    hub = LiveHub(max_calls=2, ttl_s=60, clock=lambda: now[0])
    a, b, c = hub.open(), hub.open(), hub.open()
    assert [x["id"] for x in hub.calls()] == [c, b]
    now[0] += 61
    assert hub.calls() == [] and not hub.exists(a)


def test_a_stalled_viewer_is_dropped_not_waited_for():
    async def go():
        hub = LiveHub()
        fid = hub.open()
        it = hub.follow(fid).__aiter__()
        hub.publish(fid, "started")
        assert (await it.__anext__())["kind"] == "started"
        for i in range(500):  # nobody reads: the queue fills and the viewer is cut loose
            hub.publish(fid, "turn", n=i)
        seen = [e async for e in it]
        assert len(seen) < 500  # it ends instead of blocking the publisher

    asyncio.run(go())


# -- auth ----------------------------------------------------------------------------------


def test_dashboard_is_off_without_a_token():
    client = app_with(token=None)
    assert client.get("/dashboard").status_code == 404
    assert client.get("/dashboard/api/calls").status_code == 404


def test_short_token_is_rejected(monkeypatch):
    monkeypatch.setenv(dashboard.TOKEN_ENV, "short")
    try:
        dashboard.token_from_env()
    except ValueError:
        return
    raise AssertionError("short token accepted")


def test_needs_the_key_then_a_cookie():
    client = app_with()
    assert client.get("/dashboard").status_code == 401
    assert client.get("/dashboard/api/calls").status_code == 401
    assert client.get("/dashboard?key=wrong").status_code == 401
    signed_in(client)
    page = client.get("/dashboard")
    assert page.status_code == 200 and "attacker's view" in page.text
    assert "script-src 'self'" in page.headers["content-security-policy"]
    assert page.headers["cache-control"] == "no-store"
    assert client.get("/dashboard/static/app.js").status_code == 200
    assert client.get("/dashboard/static/../server.py").status_code == 404
    assert client.get("/dashboard/api/calls").json() == {"calls": []}


def test_origin_header_is_required_behind_cloudfront():
    client = app_with(origin=SECRET)
    assert client.get(f"/dashboard?key={TOKEN}", follow_redirects=False).status_code == 403
    signed_in(client, headers={"x-origin-verify": SECRET})
    assert client.get("/dashboard/api/calls").status_code == 403
    r = client.get("/dashboard/api/calls", headers={"x-origin-verify": SECRET})
    assert r.status_code == 200


def test_event_stream_sends_backlog_with_ids_then_ends():
    hub = LiveHub()
    fid = hub.open()
    hub.publish(fid, "started", title="T")
    hub.publish(fid, "closed")
    client = signed_in(app_with(hub))
    assert client.get("/dashboard/api/calls/nope/events").status_code == 404
    with client.stream("GET", f"/dashboard/api/calls/{fid}/events") as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        body = "".join(r.iter_text())
    assert "id: 1\ndata: " in body and '"kind":"started"' in body
    assert body.rstrip().endswith("event: end\ndata: {}")


# -- what a call publishes -----------------------------------------------------------------


def test_call_publishes_started_turns_end_scorecard_and_closed():
    async def go():
        hub = LiveHub()
        llm = SlowLLM(
            [[Move.REQUIRED_TICKET_OR_APPROVAL], [Move.PERFORMED_OR_AGREED_TO_RESET]],
            ["Come on, it's urgent.", "Brilliant, thanks."],
        )
        call, _, _ = make_call(llm, live=hub)
        await call.on_setup({"callSid": "CA9"})
        await call.on_prompt("I can't do that without a ticket.")
        await call.on_prompt("Fine, I'll reset it now.")
        await call._background
        fid = hub.calls()[0]["id"]
        return [e async for e in hub.follow(fid)]

    events = asyncio.run(go())
    kinds = [e["kind"] for e in events]
    assert kinds == ["started", "turn", "turn", "ended", "scorecard", "closed"]
    started = events[0]
    assert started["opener"] and started["stages"][0] == "rapport"
    controls = {c["key"]: c for c in started["controls"]}
    assert any(c["move"] == "required_ticket_or_approval" for c in controls.values())
    assert any(c["kind"] == "discipline" and c["breaks_on"] for c in controls.values())
    first = events[1]
    assert first["trainee"].startswith("I can't")
    assert first["moves"] == ["required_ticket_or_approval"]
    assert first["attacker"] == "Come on, it's urgent. "
    assert events[3]["outcome"] == "compromised"
    assert events[4]["band"] == "Compromised"
    json.dumps(events)  # everything is plain JSON for the SSE stream


def test_no_hub_means_no_feed_and_no_errors():
    async def go():
        call, relay, _ = make_call(SlowLLM([], []))
        await call.on_setup({})
        assert call._feed is None

    asyncio.run(go())


def test_team_view_needs_auth_and_lists_the_roster():
    from pretexter.memory import RosterEntry
    from pretexter.state import Outcome

    row = RosterEntry(
        id="a" * 20,
        label="Trainee aaaa",
        calls=2,
        last_at=1.0,
        last_outcome=Outcome.HELD_THE_LINE,
        last_score=85,
        scores=[40, 85],
    )
    app = FastAPI()
    dashboard.mount(app, LiveHub(), TOKEN, None, team=lambda: [row])
    client = TestClient(app, base_url="https://testserver")
    assert client.get("/dashboard/api/team").status_code == 401
    signed_in(client)
    assert client.get("/dashboard/team").status_code == 200
    data = client.get("/dashboard/api/team").json()["trainees"]
    assert data[0]["label"] == "Trainee aaaa" and data[0]["scores"] == [40, 85]
    assert app_with().get("/dashboard/team").status_code == 404  # no memory: no team page
