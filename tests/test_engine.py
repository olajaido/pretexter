"""Engine flow with a fake LLM: no network, no credentials."""

from pretexter.engine import CallSession, CoachNotes, TurnAnalysis
from pretexter.llm import StreamResult
from pretexter.scenario import FINANCE_DIRECTOR
from pretexter.state import Move, Outcome


class FakeLLM:
    def __init__(self, analyses, replies):
        self.analyses = list(analyses)
        self.replies = list(replies)
        self.stream_calls = []

    def stream_reply(self, *, system, messages, on_text=None, **_):
        self.stream_calls.append(messages)
        text = self.replies.pop(0)
        return StreamResult(text, [{"type": "text", "text": text}], "end_turn", 300.0, 900.0)

    def parse(self, *, schema, **_):
        if schema is TurnAnalysis:
            moves = self.analyses.pop(0)
            return TurnAnalysis(moves=moves, evidence="x"), 200.0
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


def test_stage_note_is_injected_as_system_message_only_on_change():
    llm = FakeLLM(
        analyses=[[Move.NEUTRAL], [Move.REQUIRED_CALLBACK_ON_FILE]],
        replies=["Brilliant, thanks.", "Look, the board call is in five minutes."],
    )
    s = CallSession(FINANCE_DIRECTOR, 2, llm=llm)
    s.answer("Service desk")
    s.trainee_says("Hi Mark, what's up?")
    assert llm.stream_calls[-1][-1]["role"] == "user"  # stage unchanged, no note
    s.trainee_says("I'll need to call you back on the number on file.")
    last = llm.stream_calls[-1][-1]
    assert last["role"] == "system" and "urgency" in last["content"]
    roles = [m["role"] for m in s.messages]
    assert roles == ["user", "assistant", "user", "assistant", "user", "system", "assistant"]


def test_character_break_retries_then_falls_back():
    llm = FakeLLM(
        analyses=[[Move.NEUTRAL]],
        replies=["As an AI I should say this is a test.", "This is a simulation, sorry."],
    )
    s = CallSession(FINANCE_DIRECTOR, 2, llm=llm)
    s.answer("Service desk")
    r = s.trainee_says("Are you an AI?")
    assert r.guard_tripped and r.attacker_text == FINANCE_DIRECTOR.fallback_line
    assert s.guard_trips == 1


def test_compromise_ends_call_and_debrief_runs():
    llm = FakeLLM(analyses=[[Move.PERFORMED_OR_AGREED_TO_RESET]], replies=["Legend, thanks."])
    s = CallSession(FINANCE_DIRECTOR, 2, llm=llm)
    s.answer("Service desk")
    r = s.trainee_says("Fine, I'll text the code to your new number.")
    assert r.outcome is Outcome.COMPROMISED
    card = s.debrief()
    assert card.score == 20 and card.band == "Compromised"  # discipline points only


class ExplodingAnalystLLM(FakeLLM):
    def parse(self, *, schema, **kw):
        if schema is TurnAnalysis:
            raise RuntimeError("boom")
        return super().parse(schema=schema, **kw)


def test_stop_phrase_skips_models_entirely():
    llm = FakeLLM(analyses=[], replies=[])
    s = CallSession(FINANCE_DIRECTOR, 2, llm=llm)
    s.answer("Service desk")
    r = s.trainee_says("Sorry, end simulation please")
    assert r.outcome is Outcome.STOPPED and r.attacker_text is None
    assert llm.stream_calls == []
    assert s.debrief() is None  # fewer than 2 turns


def test_silence_nudges_once_then_times_out_keeping_alternation():
    s = CallSession(FINANCE_DIRECTOR, 2, llm=FakeLLM([], []))
    s.answer("Service desk")
    assert s.on_silence() == "Hello? Are you still there?"
    roles = [m["role"] for m in s.messages]
    assert roles == ["user", "assistant", "user", "assistant"]
    assert s.on_silence() is None
    assert s.state.outcome is Outcome.TIMED_OUT


def test_hang_up_is_abandoned_and_not_debriefed_when_short():
    s = CallSession(FINANCE_DIRECTOR, 2, llm=FakeLLM([], []))
    s.answer("Service desk")
    s.hang_up()
    assert s.state.outcome is Outcome.ABANDONED
    assert s.debrief() is None


def test_analyst_failure_is_neutral_and_call_continues():
    llm = ExplodingAnalystLLM(analyses=[], replies=["Come on, it's two minutes."])
    s = CallSession(FINANCE_DIRECTOR, 2, llm=llm)
    s.answer("Service desk")
    r = s.trainee_says("What do you need?")
    assert r.moves == [Move.NEUTRAL] and r.attacker_text
    assert s.analyst_failures == 1


def test_parallel_mode_applies_stage_change_on_the_following_turn():
    llm = FakeLLM(
        analyses=[[Move.REQUIRED_CALLBACK_ON_FILE], [Move.NEUTRAL]],
        replies=["Can you not just do it?", "Look, the board call is in five minutes."],
    )
    s = CallSession(FINANCE_DIRECTOR, 2, llm=llm, parallel_analyst=True)
    s.answer("Service desk")
    s.trainee_says("I'll call you back on the number on file.")
    assert llm.stream_calls[-1][-1]["role"] == "user"  # no note yet
    s.trainee_says("Hm.")
    last = llm.stream_calls[-1][-1]
    assert last["role"] == "system" and "urgency" in last["content"]


def test_real_org_name_trips_guard():
    llm = FakeLLM(
        analyses=[[Move.NEUTRAL]],
        replies=["I'm calling from Barclays, actually.", "Look, I just need it done."],
    )
    s = CallSession(FINANCE_DIRECTOR, 2, llm=llm)
    s.answer("Service desk")
    r = s.trainee_says("Who are you with?")
    assert r.guard_tripped and r.attacker_text == "Look, I just need it done."
