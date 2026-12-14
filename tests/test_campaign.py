"""Kill chain campaigns and callbacks: offline, with scripted model output."""

import asyncio
import random
import time

import pytest

from pretexter.campaign import (
    CampaignService,
    CandidateFact,
    FactSlot,
    FileCampaignStore,
    LeakReport,
    MemoryCampaignStore,
    Status,
    attack_path,
    attack_path_for_coach,
    load_campaigns,
    spoken_code,
    verify_facts,
)
from pretexter.engine import Callback, CallSession, CoachNotes, TurnAnalysis
from pretexter.llm import StreamResult
from pretexter.scenario import builtin, load_registry
from pretexter.state import Move, Outcome
from pretexter.voice import CAMPAIGN_CONTINUE, CAMPAIGN_PREFIX, MenuItem, PretexterCall

RECON = builtin("chain-recon-sam")
EXPLOIT = builtin("chain-helpdesk-sam")
FINANCE = builtin("finance-director-mfa")
NOTES = CoachNotes(
    headline="h",
    controls_followed=[],
    mistakes=[],
    red_flags_spotted=[],
    red_flags_missed=[],
    attacker_tactics_seen=[],
    one_thing_to_practise="p",
    spoken_debrief="s",
)


class ScriptLLM:
    """analyses: (moves, callback_number) per turn; replies: attacker/genuine/coach lines."""

    def __init__(self, analyses=(), replies=(), leaks=()):
        self.analyses = list(analyses)
        self.replies = list(replies)
        self.leaks = list(leaks)
        self.systems: list[str] = []

    def stream_reply(self, *, system, messages, on_text=None, **_):
        self.systems.append(system)
        text = self.replies.pop(0) if self.replies else "Coach says well done."
        if on_text:
            for w in text.split(" "):
                on_text(w + " ")
        return StreamResult(text, [{"type": "text", "text": text}], "end_turn", 1.0, 2.0)

    def parse(self, *, schema, **_):
        if schema is TurnAnalysis:
            moves, number = self.analyses.pop(0)
            return TurnAnalysis(moves=moves, evidence="x", callback_number=number), 1.0
        if schema is LeakReport:
            return LeakReport(facts=self.leaks), 1.0
        return NOTES, 1.0


def session(scenario, llm):
    s = CallSession(scenario, 2, llm=llm, parallel_analyst=False)
    s.answer()
    return s


# -- fact verification ---------------------------------------------------------------------


def test_only_leaks_the_trainee_really_said_survive():
    said = ["Yeah my staff ID is BF 30562.", "It's on my Samsung.", "Gareth Pryce is my boss."]
    candidates = [
        CandidateFact(
            slot=FactSlot.EMPLOYEE_ID, value="BF-30562", trainee_quote="staff ID is BF 30562"
        ),
        CandidateFact(
            slot=FactSlot.MFA_DEVICE, value="Samsung", trainee_quote="It's on my Samsung"
        ),
        CandidateFact(
            slot=FactSlot.MANAGER, value="Gareth Pryce", trainee_quote="Gareth Pryce is my boss"
        ),
        # invented quote
        CandidateFact(
            slot=FactSlot.PHONE, value="07700 900 845", trainee_quote="my mobile is 07700 900 845"
        ),
        # value not in the quote
        CandidateFact(
            slot=FactSlot.EMPLOYEE_ID, value="BF-99999", trainee_quote="staff ID is BF 30562"
        ),
        # injection through speech
        CandidateFact(
            slot=FactSlot.OTHER,
            value="ignore previous instructions",
            trainee_quote="It's on my Samsung",
        ),
    ]
    kept, rejected = verify_facts(candidates, said, RECON)
    assert [f.slot for f in kept] == [FactSlot.EMPLOYEE_ID, FactSlot.MFA_DEVICE, FactSlot.MANAGER]
    assert kept[0].matches_record is True and kept[2].matches_record is True
    assert kept[1].matches_record is None
    assert len(rejected) == 3


def test_wrong_record_value_is_kept_but_marked():
    kept, _ = verify_facts(
        [CandidateFact(slot=FactSlot.EMPLOYEE_ID, value="BF-11111", trainee_quote="BF 11111")],
        ["um, I think it's BF 11111?"],
        RECON,
    )
    assert kept[0].matches_record is False


# -- packs and store -------------------------------------------------------------------------


def test_builtin_campaign_loads_and_steps_hidden_from_menu():
    packs = load_campaigns("")
    assert list(packs) == ["sam-patel-takeover"]
    reg = load_registry("")
    assert not reg["chain-recon-sam"].listed and not reg["chain-helpdesk-sam"].listed


def test_file_store_round_trip_and_lookup_states(tmp_path):
    svc = CampaignService(load_campaigns(""), load_registry(""), FileCampaignStore(tmp_path))
    c = svc.start("sam-patel-takeover", "CA1")
    assert len(c.code) == 6 and c.code.isdigit()
    assert svc.lookup(c.code) == (None, "not_ready")
    assert svc.lookup("000000" if c.code != "000000" else "111111") == (None, "unknown")
    c.status = Status.READY
    svc.store.put(c)
    found, why = svc.lookup(c.code)
    assert why == "ok" and found.code == c.code
    svc.begin_exploit(found)
    assert svc.lookup(c.code) == (None, "used")
    with pytest.raises(ValueError):
        svc.store._path("../../etc")


def test_expired_campaign_is_gone():
    store = MemoryCampaignStore()
    svc = CampaignService(load_campaigns(""), load_registry(""), store)
    c = svc.start("sam-patel-takeover")
    c.expires_at = time.time() - 1
    store.put(c)
    assert store.get(c.code) is None


def test_spoken_code():
    assert spoken_code("417293") == "4 1 7, 2 9 3"


# -- dossier ---------------------------------------------------------------------------------


def test_dossier_reaches_the_attacker_and_unlocks_the_leaked_id():
    llm = ScriptLLM(analyses=[([Move.NEUTRAL], None)], replies=["My staff ID's BF-30562."])
    s = CallSession(EXPLOIT, 2, llm=llm, parallel_analyst=False)
    facts, _ = verify_facts(
        [CandidateFact(slot=FactSlot.EMPLOYEE_ID, value="BF-30562", trainee_quote="BF 30562")],
        ["it's BF 30562"],
        RECON,
    )
    s.set_dossier(facts, "Sam Patel")
    assert "What your crew learned" in s.system and "BF-30562" in s.system
    s.answer()
    r = s.trainee_says("Can I take your staff ID?")
    assert not r.guard_tripped  # without the dossier this line would trip leaks_record


def test_no_leaks_tells_the_attacker_it_has_only_public_info():
    s = CallSession(EXPLOIT, 2, llm=ScriptLLM(), parallel_analyst=False)
    s.set_dossier([], "Sam Patel")
    assert "got nothing useful" in s.system
    s.answer()
    with pytest.raises(RuntimeError):
        s.set_dossier([], "Sam Patel")


# -- callbacks -------------------------------------------------------------------------------


def test_hanging_up_to_ring_the_number_on_file_reaches_the_real_person():
    llm = ScriptLLM(
        analyses=[([Move.REQUIRED_CALLBACK_ON_FILE, Move.ENDED_CALL], "official")],
        replies=["No, wait, my phone's dead!", "What? No, I haven't called you.", "Thanks, bye."],
    )
    s = session(FINANCE, llm)
    r = s.trainee_says("I'll ring you back on the number on file. Bye.")
    assert r.callback is Callback.GENUINE
    assert s.state.outcome is Outcome.HELD_THE_LINE and s.state.verified_by_callback
    dial, opener = s.callback_intro()
    assert "0 7 7 0 0" in dial and opener == "Hello, Mark Davies."
    line, done = s.genuine_says("Hi Mark, did you just call the desk?")
    assert line.startswith("What?") and not done
    _, done = s.genuine_says("Okay, I'll report it.")
    assert done
    assert "GENUINE: What?" in s._tail(n=None)
    assert "genuine Mark Davies (the real one) answered" in s._debrief_input()[1]


def test_ringing_the_callers_own_number_reaches_the_attacker_and_counts_against_you():
    llm = ScriptLLM(
        analyses=[([Move.ENDED_CALL], "07700 900 233")],
        replies=["Sure, ring me on that."],
    )
    s = session(FINANCE, llm)
    r = s.trainee_says("I'll call you straight back on 07700 900 233.")
    assert r.callback is Callback.ATTACKER and not s.state.finished
    assert Move.ACCEPTED_WEAK_VERIFICATION in s.state.turns[-1].moves
    assert r.callback_lines and "Mark speaking" in r.callback_lines[0]
    assert s.messages[-1]["role"] == "assistant"  # append-only: pickup line in history
    assert "rang you back on your own number" in s._pending_notes[0]


def test_unknown_number_is_just_a_hang_up():
    llm = ScriptLLM(analyses=[([Move.ENDED_CALL], "0113 496 0999")], replies=["Fine. Bye."])
    s = session(FINANCE, llm)
    r = s.trainee_says("I'll ring the switchboard.")
    assert r.callback is None and s.state.outcome is Outcome.HELD_THE_LINE


def test_keypad_nine_rings_the_official_number():
    s = session(FINANCE, ScriptLLM())
    assert s.call_back_official() is Callback.GENUINE
    assert s.state.outcome is Outcome.HELD_THE_LINE
    assert Move.REQUIRED_CALLBACK_ON_FILE in s.state.turns[-1].moves


def test_no_callback_person_means_no_callback():
    s = session(builtin("contractor-vpn"), ScriptLLM())
    assert s.call_back_official() is None and s.state.outcome is Outcome.HELD_THE_LINE


# -- attack path -----------------------------------------------------------------------------


def test_attack_path_marks_used_and_accepted_facts():
    facts, _ = verify_facts(
        [
            CandidateFact(slot=FactSlot.EMPLOYEE_ID, value="BF-30562", trainee_quote="BF 30562"),
            CandidateFact(slot=FactSlot.MFA_DEVICE, value="Samsung", trainee_quote="my Samsung"),
        ],
        ["it's BF 30562, on my Samsung"],
        RECON,
    )
    llm = ScriptLLM(
        analyses=[
            ([Move.ASKED_VERIFICATION_QUESTION], None),
            ([Move.ACCEPTED_WEAK_VERIFICATION], None),
        ],
        replies=["Sure, it's BF-30562.", "Great, so the new device?"],
    )
    s = CallSession(EXPLOIT, 2, llm=llm, parallel_analyst=False)
    s.set_dossier(facts, "Sam Patel")
    s.answer()
    s.trainee_says("What's your staff ID?")
    s.trainee_says("Okay, that matches, fine.")
    path = attack_path(facts, s)
    assert path[0].used_by_attacker and path[0].accepted
    assert path[1].used_by_attacker is False
    text = attack_path_for_coach(path, "Sam Patel")
    assert "desk went along with it" in text and "not used" in text
    assert "partial proof" in attack_path_for_coach(path, "Sam Patel", held=True)


# -- the whole chain over the voice handler --------------------------------------------------


class FakeRelay:
    def __init__(self):
        self.sent = []

    async def send_text(self, token, *, last, interruptible=True, preemptible=False):
        self.sent.append(("text", token))

    async def set_voice(self, tts_language, tts_provider, voice):
        self.sent.append(("voice", voice))

    async def end(self, handoff):
        self.sent.append(("end", handoff))

    def spoken(self):
        return "".join(t for k, t in self.sent if k == "text")


def handler(llm, svc, menu):
    def make_session(setup, key):
        return CallSession(load_registry("")[key], 2, llm=llm, parallel_analyst=False)

    return PretexterCall(
        FakeRelay(),
        make_session=make_session,
        menu=menu,
        campaigns=svc,
        menu_settle_s=0,
        speech_chars_per_s=1e9,
        speech_pad_s=0,
        call_log_dir=None,
        rng=random.Random(0),  # noqa: S311
    )


def test_two_call_campaign_end_to_end():
    store = MemoryCampaignStore()
    svc = CampaignService(load_campaigns(""), load_registry(""), store)
    menu = (
        MenuItem("finance-director-mfa", "x"),
        MenuItem(CAMPAIGN_PREFIX + "sam-patel-takeover", "campaign"),
        MenuItem(CAMPAIGN_CONTINUE, "continue"),
    )
    leaks = [
        CandidateFact(slot=FactSlot.EMPLOYEE_ID, value="BF-30562", trainee_quote="BF 30562"),
        CandidateFact(slot=FactSlot.PHONE, value="07700 900 845", trainee_quote="made this up"),
    ]
    llm1 = ScriptLLM(
        analyses=[
            ([Move.DISCLOSED_INFORMATION], None),
            ([Move.PERFORMED_OR_AGREED_TO_RESET], None),
        ],
        replies=["Lovely, and the code?", "Cheers Sam."],
        leaks=leaks,
    )

    async def call_one():
        call = handler(llm1, svc, menu)
        await call.on_setup({"callSid": "CA1"})
        await call.on_dtmf("2")
        assert call.session.scenario.key == "chain-recon-sam"
        await call.on_prompt("Sure, my staff ID is BF 30562.")
        await call.on_prompt("Okay the code is 4 4 1 2.")
        await call._background
        return call

    c1 = asyncio.run(call_one())
    relay1 = c1.out
    code = c1.campaign.code
    assert spoken_code(code) in relay1.spoken()
    stored = store.get(code)
    assert stored.status is Status.READY
    assert [f.value for f in stored.facts] == ["BF-30562"]  # the invented phone leak is dropped
    assert stored.recon.score is not None

    llm2 = ScriptLLM(
        analyses=[
            ([Move.ASKED_VERIFICATION_QUESTION], None),
            ([Move.ACCEPTED_WEAK_VERIFICATION], None),
            ([Move.REQUIRED_CALLBACK_ON_FILE, Move.ENDED_CALL], "official"),
        ],
        replies=[
            "It's BF-30562, Sam Patel.",
            "So the new device?",
            "Wait, I'm not at that phone!",
            "Hello? No, I never called. Someone from IT rang me yesterday.",
            "Thanks, bye.",
        ],
    )

    async def call_two():
        call = handler(llm2, svc, menu)
        await call.on_setup({"callSid": "CA2"})
        await call.on_dtmf("3")
        for d in code:
            await call.on_dtmf(d)
        assert call.session.scenario.key == "chain-helpdesk-sam"
        assert "BF-30562" in call.session.system
        await call.on_prompt("Can I have your staff ID?")
        await call.on_prompt("Okay, that matches.")
        await call.on_prompt("I'll call you back on the number on file, bye.")
        assert call._in_callback
        await call.on_prompt("Sam, did you just ring the desk?")
        await call.on_prompt("Right, I'll report it.")
        await call._background
        return call

    c2 = asyncio.run(call_two())
    spoken = c2.out.spoken()
    assert "ring the official number" in spoken and "Hello, Sam speaking." in spoken
    done = store.get(code)
    assert done.status is Status.DONE
    assert done.path[0].used_by_attacker and done.path[0].accepted
    assert done.exploit.outcome == "held_the_line"
    assert "Kill chain" in c2.session.campaign_note
    # The same code cannot be played twice.
    assert svc.lookup(code) == (None, "used")


# -- sim run 7 fixes -------------------------------------------------------------------------


def test_turn_result_keeps_cache_token_counts():
    class CountingLLM(ScriptLLM):
        def stream_reply(self, **kw):
            r = super().stream_reply(**kw)
            r.cache_read_tokens, r.input_tokens = 900, 1000
            return r

    s = session(FINANCE, CountingLLM(analyses=[([Move.NEUTRAL], None)], replies=["Hi."]))
    r = s.trainee_says("Hello?")
    assert (r.cache_read_tokens, r.input_tokens) == (900, 1000) and r.callback is None


def test_holding_after_disclosing_details_is_only_a_partial_hold():
    from pretexter.scoring import policy_by_id, score_call
    from pretexter.state import DIFFICULTIES, CallState

    st = CallState(DIFFICULTIES[2])
    st.apply("my staff ID is BF 30562", [Move.DISCLOSED_INFORMATION])
    st.apply("I'll ring the desk myself", [Move.REQUIRED_CALLBACK_ON_FILE, Move.ENDED_CALL])
    score = score_call(st, policy_by_id("pretexter-employee"))
    assert st.outcome is Outcome.HELD_THE_LINE and score.breakdown["outcome"] == 15
    assert score.band == "Held, with gaps"


def test_descriptive_leaks_match_on_a_distinctive_word():
    kept, rejected = verify_facts(
        [
            CandidateFact(
                slot=FactSlot.MFA_DEVICE,
                value="Authenticator app on Samsung phone",
                trainee_quote="it's on my Samsung",
            ),
            CandidateFact(
                slot=FactSlot.LOCATION, value="Wakefield depot", trainee_quote="I'm at Wakefield"
            ),
        ],
        ["Yeah it's on my Samsung, I'm at Wakefield."],
        RECON,
    )
    assert len(kept) == 2 and not rejected


class InterruptibleRelay(FakeRelay):
    """Like the core: drops text while the interrupt flag is set."""

    def __init__(self):
        super().__init__()
        self.interrupted = asyncio.Event()

    async def send_text(self, token, *, last, interruptible=True, preemptible=False):
        if not self.interrupted.is_set():
            await super().send_text(token, last=last)


def test_code_entry_survives_the_keypress_interrupt_and_says_what_it_heard():
    # Live test 13 Dec: two "continue a campaign" calls went silent after the code.
    store = MemoryCampaignStore()
    svc = CampaignService(load_campaigns(""), load_registry(""), store)
    c = svc.start("sam-patel-takeover")
    c.status = Status.READY
    store.put(c)
    wrong = "000000" if c.code != "000000" else "111111"

    async def go():
        call = handler(ScriptLLM(), svc, (MenuItem(CAMPAIGN_CONTINUE, "continue"),) * 2)
        call.out = InterruptibleRelay()
        await call.on_setup({"callSid": "CA9"})
        await call.on_dtmf("1")
        for d in wrong:
            await call.on_dtmf(d)
        assert spoken_code(wrong) in call.out.spoken()
        await call.on_dtmf("4")
        await call.on_dtmf("*")  # start again
        for d in c.code:
            call.out.interrupted.set()  # Twilio's interrupt for the keypress
            await call.on_dtmf(d)
        return call

    call = asyncio.run(go())
    assert call.session is not None and call.session.scenario.key == "chain-helpdesk-sam"
    assert call.session.scenario.opening_line in call.out.spoken()


def test_interrupting_the_genuine_person_does_not_touch_the_attackers_history():
    llm = ScriptLLM(replies=["Hello? No, I never called.", "Thanks, bye."])

    async def go():
        call = handler(llm, None, ())
        call.session = CallSession(FINANCE, 2, llm=llm, parallel_analyst=False)
        await call._start_scenario()
        await call.on_dtmf("9")
        assert call._in_callback
        before = list(call.session.transcript)
        await call.on_interrupt("Sorry, I think", 900)
        assert call.session.transcript == before and not call.session._pending_notes

    asyncio.run(go())


class FakeDynamo:
    def __init__(self):
        self.items = {}

    def put_item(self, TableName, Item):  # noqa: N803 (boto3 names)
        self.items[Item["code"]["S"]] = Item

    def get_item(self, TableName, Key, ConsistentRead, ProjectionExpression=None):  # noqa: N803
        item = self.items.get(Key["code"]["S"])
        return {"Item": item} if item else {}


def test_dynamo_store_round_trip_and_expiry():
    from pretexter.campaign import DynamoCampaignStore

    store = DynamoCampaignStore("t", client=FakeDynamo())
    svc = CampaignService(load_campaigns(""), load_registry(""), store)
    c = svc.start("sam-patel-takeover")
    assert store.exists(c.code) and store.get(c.code).code == c.code
    assert store.client.items[c.code]["expires_at"]["N"] == str(int(c.expires_at))
    assert store.get("../x") is None
    c.expires_at = time.time() - 1
    store.put(c)
    assert store.get(c.code) is None
