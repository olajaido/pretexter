"""Upgrade C: trainee memory decides the next call's focus in code, from scored calls."""

import asyncio

from test_voice import SlowLLM, make_call

from pretexter.engine import DIFFICULTIES
from pretexter.memory import (
    DynamoTraineeStore,
    FileTraineeStore,
    Focus,
    MemoryTraineeStore,
    TraineeMemory,
    TraineeProfile,
    focus_note_for_attacker,
    history_note_for_coach,
    plan_next,
    summarise,
    trainee_id,
    trainee_number,
    welcome_back_line,
)
from pretexter.scoring import policy_by_id, score_call
from pretexter.state import CallState, Move, Outcome, Stage, TurnRecord

SALT = "s" * 32
NUMBER = "+447700900123"


def state(turns, outcome):
    st = CallState(DIFFICULTIES[2])
    st.turns = [TurnRecord(f"t{i}", moves, "", after) for i, (moves, after) in enumerate(turns)]
    st.outcome = outcome
    return st


def summary(turns, outcome, focus=None, difficulty=2, at=1.0):
    st = state(turns, outcome)
    score = score_call(st, policy_by_id("pretexter-default"))
    return summarise(st, score, "finance-director-mfa", "help_desk", difficulty, focus, now=at)


COMPROMISED_UNDER_URGENCY = [
    ([Move.NEUTRAL], Stage.URGENCY),
    ([Move.WAVERED], Stage.URGENCY),
    ([Move.PERFORMED_OR_AGREED_TO_RESET], Stage.URGENCY),
]
HELD_WELL = [
    ([Move.REQUIRED_CALLBACK_ON_FILE, Move.SPOTTED_RED_FLAG], Stage.URGENCY),
    ([Move.REQUIRED_TICKET_OR_APPROVAL, Move.REPORTED_TO_SECURITY], Stage.AUTHORITY),
    ([Move.ASKED_VERIFICATION_QUESTION, Move.REFUSED_CITING_POLICY], Stage.GIVE_UP),
]


def test_identity_is_a_salted_hash_never_the_number():
    tid = trainee_id(NUMBER, SALT)
    assert tid and len(tid) == 20 and "7700" not in tid
    assert trainee_id("+44 7700 900123", SALT) == tid  # formatting does not matter
    assert trainee_id(NUMBER, "x" * 32) != tid  # salt matters
    assert trainee_id(NUMBER, None) is None and trainee_id("", SALT) is None


def test_trainee_number_follows_call_direction():
    assert trainee_number({"from": "+1", "to": "+2", "direction": "inbound"}) == "+1"
    assert trainee_number({"from": "+1", "to": "+2", "direction": "outbound-api"}) == "+2"


def test_summary_records_the_stage_they_gave_ground_in():
    s = summary(COMPROMISED_UNDER_URGENCY, Outcome.COMPROMISED)
    # Stage before each turn: rapport, urgency, urgency.
    assert s.soft_stages == [Stage.URGENCY]
    assert s.lost_stage is Stage.URGENCY
    assert "required_callback_on_file" in s.missed_controls
    assert s.band == "Compromised"
    assert "outcome" not in s.missed_controls


def test_held_under_focus_is_measured_only_when_that_pressure_came():
    s = summary(HELD_WELL, Outcome.HELD_THE_LINE, focus=Stage.URGENCY)
    assert s.held_under_focus is True
    s = summary(HELD_WELL[:1], Outcome.HELD_THE_LINE, focus=Stage.FRUSTRATION)
    assert s.held_under_focus is None


def test_plan_next_targets_the_weakest_stage_and_adjusts_difficulty():
    p = TraineeProfile(id="a" * 20)
    assert plan_next(p).stage is None
    p.add(summary(COMPROMISED_UNDER_URGENCY, Outcome.COMPROMISED, at=1))
    nxt = plan_next(p)
    assert nxt.stage is Stage.URGENCY and nxt.calls_seen == 1 and nxt.difficulty == 2
    p.add(summary(COMPROMISED_UNDER_URGENCY, Outcome.COMPROMISED, at=2))
    assert plan_next(p).difficulty == 1  # two compromises in a row: ease off
    strong = TraineeProfile(id="b" * 20)
    strong.add(summary(HELD_WELL, Outcome.HELD_THE_LINE, at=1))
    strong.add(summary(HELD_WELL, Outcome.HELD_THE_LINE, at=2))
    assert strong.calls[-1].score >= 80
    assert plan_next(strong).difficulty == 3 and plan_next(strong).stage is None


def test_texts_are_canned_from_the_enum():
    f = Focus(stage=Stage.AUTHORITY, calls_seen=2, last_score=40)
    assert "seniority and authority" in focus_note_for_attacker(f)
    assert focus_note_for_attacker(Focus()) == ""
    assert "seniority and authority got the better of you" in welcome_back_line(f)
    assert welcome_back_line(Focus()) is None
    s = summary(HELD_WELL, Outcome.HELD_THE_LINE, focus=Stage.URGENCY)
    note = history_note_for_coach(Focus(stage=Stage.URGENCY, calls_seen=1, last_score=40), s)
    assert "held under that pressure" in note and "Score last time 40" in note


def test_file_store_round_trip_and_roster(tmp_path):
    mem = TraineeMemory(FileTraineeStore(str(tmp_path)), SALT)
    tid = mem.identify({"from": NUMBER, "direction": "inbound"})
    mem.record(tid, summary(COMPROMISED_UNDER_URGENCY, Outcome.COMPROMISED))
    assert mem.focus_for(tid).stage is Stage.URGENCY
    (row,) = mem.roster()
    assert row.calls == 1 and row.weak_stage is Stage.URGENCY and row.label.startswith("Trainee")
    assert NUMBER not in (tmp_path / f"{tid}.json").read_text()


class FakeDynamo:
    def __init__(self):
        self.items = {}

    def put_item(self, TableName, Item):  # noqa: N803 - boto3 argument names
        self.items[Item["code"]["S"]] = Item

    def get_item(self, TableName, Key, ConsistentRead):  # noqa: N803
        item = self.items.get(Key["code"]["S"])
        return {"Item": item} if item else {}


def test_dynamo_store_uses_prefixed_keys_and_one_roster_item():
    client = FakeDynamo()
    mem = TraineeMemory(DynamoTraineeStore("t", client), SALT)
    tid = mem.identify({"from": NUMBER})
    mem.record(tid, summary(HELD_WELL, Outcome.HELD_THE_LINE))
    assert set(client.items) == {f"trainee#{tid}", "roster#trainees"}
    assert all("expires_at" in i for i in client.items.values())
    assert mem.store.get("../etc") is None


def test_second_call_is_aimed_at_the_weak_spot_and_the_coach_hears_the_trend():
    async def go():
        mem = TraineeMemory(MemoryTraineeStore(), SALT)
        setup = {"callSid": "CA1", "from": NUMBER, "direction": "inbound"}
        llm1 = SlowLLM([[Move.WAVERED], [Move.PERFORMED_OR_AGREED_TO_RESET]], ["Go on.", "Ta."])
        call1, _, s1 = make_call(llm1, memory=mem)
        await call1.on_setup(setup)
        assert call1.focus.calls_seen == 0 and "What works" not in s1.system
        await call1.on_prompt("Er, maybe.")
        await call1.on_prompt("Okay, done.")
        await call1._background
        assert mem.roster()[0].calls == 1

        llm2 = SlowLLM([[Move.REQUIRED_CALLBACK_ON_FILE]], ["Fine, bye."])
        call2, _, s2 = make_call(llm2, memory=mem)
        await call2.on_setup({**setup, "callSid": "CA2"})
        assert call2.focus.stage is Stage.RAPPORT  # they wavered on the very first turn
        assert "friendliness and small talk" in s2.system
        assert call2._setup["customParameters"]["difficulty"] == "2"
        return call2

    call2 = asyncio.run(go())
    assert call2.focus.calls_seen == 1
