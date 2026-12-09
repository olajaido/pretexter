"""Voice handler against a fake relay: no network, no Twilio, no credentials."""

import asyncio
import random
import time

from pretexter.engine import CallSession, CoachNotes, TurnAnalysis
from pretexter.llm import StreamResult
from pretexter.scenario import FINANCE_DIRECTOR
from pretexter.state import Move, Outcome
from pretexter.voice import COACH_BRIDGE, FILLERS, STOPPED_LINE, PretexterCall, Voice

SPOKEN_COACH = "You scored well. Next time, offer the callback first."


class FakeRelay:
    def __init__(self):
        self.sent: list[tuple] = []

    async def send_text(self, token, *, last, interruptible=True, preemptible=False):
        self.sent.append(("text", token, last))

    async def set_voice(self, tts_language, tts_provider, voice):
        self.sent.append(("voice", voice))

    async def end(self, handoff):
        self.sent.append(("end", handoff))

    def spoken(self) -> str:
        return "".join(t for kind, t, *_ in self.sent if kind == "text")


class SlowLLM:
    """Streams word by word after `delay` seconds; can pause mid-line for barge-in tests."""

    def __init__(self, analyses, replies, delay=0.0, word_gap=0.0):
        self.analyses, self.replies = list(analyses), list(replies)
        self.delay, self.word_gap = delay, word_gap
        self.stream_calls = []

    def stream_reply(self, *, messages, on_text=None, **_):
        self.stream_calls.append(messages)
        # Once Mark's scripted replies run out, the next stream is the spoken coach.
        text = self.replies.pop(0) if self.replies else SPOKEN_COACH
        time.sleep(self.delay)
        if on_text:
            for w in text.split(" "):
                on_text(w + " ")
                time.sleep(self.word_gap)
        return StreamResult(text, [{"type": "text", "text": text}], "end_turn", 1.0, 2.0)

    def parse(self, *, schema, **_):
        if schema is TurnAnalysis:
            return TurnAnalysis(moves=self.analyses.pop(0), evidence="x"), 1.0
        return CoachNotes(
            headline="h",
            controls_followed=[],
            mistakes=[],
            red_flags_spotted=[],
            red_flags_missed=[],
            attacker_tactics_seen=[],
            one_thing_to_practise="p",
            spoken_debrief="You held the line. Next time, offer the callback first.",
        ), 1.0


def make_call(llm, parallel=False, **kw):
    session = CallSession(FINANCE_DIRECTOR, 2, llm=llm, parallel_analyst=parallel)
    relay = FakeRelay()
    kw.setdefault("speech_chars_per_s", 1e9)  # tests don't wait for speech to "play"
    kw.setdefault("speech_pad_s", 0)
    kw.setdefault("call_log_dir", None)
    call = PretexterCall(relay, session, rng=random.Random(0), **kw)  # noqa: S311
    return call, relay, session


def test_opener_is_scripted_and_sent_whole():
    async def go():
        call, relay, _ = make_call(SlowLLM([], []))
        await call.on_setup({"callSid": "CA1"})
        assert relay.sent == [("text", FINANCE_DIRECTOR.opening_line, True)]

    asyncio.run(go())


def test_reply_streams_in_clauses_then_last_marker_and_no_filler_when_fast():
    async def go():
        llm = SlowLLM([[Move.NEUTRAL]], ["Look, I need this done, the board is waiting."])
        call, relay, _ = make_call(llm, filler_after_s=0.5)
        await call.on_setup({})
        await call.on_prompt("What's the problem?")
        texts = [s for s in relay.sent[1:] if s[0] == "text"]
        assert texts[-1] == ("text", "", True)
        assert not any(t[1].strip() in FILLERS for t in texts)
        assert "board is waiting" in relay.spoken()
        assert call.timings[0].filler_sent is False

    asyncio.run(go())


def test_filler_is_spoken_when_mark_is_slow():
    async def go():
        llm = SlowLLM([[Move.NEUTRAL]], ["Look, I need this done today."], delay=0.3)
        call, relay, _ = make_call(llm, filler_after_s=0.05)
        await call.on_setup({})
        await call.on_prompt("Hello?")
        first_reply_token = relay.sent[1][1]
        assert first_reply_token.strip() in FILLERS
        assert call.timings[0].filler_sent

    asyncio.run(go())


def test_barge_in_drops_rest_of_line_and_notes_what_was_heard():
    async def go():
        line = "Look, I really need this sorted, the board call starts in five minutes, so please."
        llm = SlowLLM(
            [[Move.NEUTRAL], [Move.REFUSED_CITING_POLICY]],
            [line, "Fine, but be quick."],
            word_gap=0.02,
        )
        call, relay, session = make_call(llm, filler_after_s=5)
        await call.on_setup({})
        turn = asyncio.create_task(call.on_prompt("What do you need?"))
        await asyncio.sleep(0.08)
        await call.on_interrupt("Look, I really need", 400)
        await turn
        assert "please" not in relay.spoken()
        assert call.timings[0].interrupted
        await call.on_prompt("Stop, I need to verify you first.")
        last_msgs = llm.stream_calls[-1]
        assert last_msgs[-1]["role"] == "system"
        assert 'only heard: "Look, I really need"' in last_msgs[-1]["content"]
        # History is append-only: the full first reply is still there.
        assert any(m["role"] == "assistant" and m["content"][0]["text"] == line for m in last_msgs)

    asyncio.run(go())


def test_stop_phrase_ends_with_stopped_line_and_no_model_call():
    async def go():
        llm = SlowLLM([], [])
        call, relay, session = make_call(llm, coach_voice=Voice("en-GB", "Google", "coach"))
        await call.on_setup({})
        await call.on_prompt("End simulation")
        assert session.state.outcome is Outcome.STOPPED
        assert ("voice", "coach") in relay.sent
        assert ("text", STOPPED_LINE, True) in relay.sent
        assert relay.sent[-1][0] == "end" and relay.sent[-1][1]["outcome"] == "stopped"
        assert llm.stream_calls == []

    asyncio.run(go())


def test_compromise_hands_over_to_coach_and_ends():
    async def go():
        llm = SlowLLM(
            [[Move.PERFORMED_OR_AGREED_TO_RESET]],
            ["Brilliant, thanks, send it to 07700 900 233."],
        )
        call, relay, session = make_call(llm)
        await call.on_setup({})
        await call.on_prompt("Okay, I'll send it now.")
        assert session.state.outcome is Outcome.COMPROMISED
        texts = [s[1] for s in relay.sent if s[0] == "text"]
        assert COACH_BRIDGE in texts
        after_bridge = "".join(texts[texts.index(COACH_BRIDGE) + 1 :])
        assert "offer the callback first" in after_bridge
        assert relay.sent[-1][0] == "end"
        await call._background  # written scorecard finishes after hang-up
        assert call.scorecard is not None

    asyncio.run(go())


def test_silence_nudges_once_then_times_out_and_debriefs():
    async def go():
        llm = SlowLLM([], [])
        call, relay, session = make_call(llm)
        await call.on_setup({})
        await call.on_silence()
        assert relay.sent[-1] == ("text", "Hello? Are you still there?", True)
        await call.on_silence()
        assert session.state.outcome is Outcome.TIMED_OUT
        assert relay.sent[-1][0] == "end"

    asyncio.run(go())


def test_close_mid_call_counts_as_abandoned():
    async def go():
        call, _, session = make_call(SlowLLM([], []))
        await call.on_setup({})
        await call.on_close()
        assert session.state.outcome is Outcome.ABANDONED

    asyncio.run(go())


def test_parallel_mode_closes_in_character_before_the_coach():
    """First real call: the classifier ended the call after Mark's reply was written, so the
    line just went to the coach (and `end` cut the coach off). Mark now closes first."""

    async def go():
        llm = SlowLLM(
            [[Move.PERFORMED_OR_AGREED_TO_RESET]],
            ["Is there really no one there who can sort this?"],
        )
        call, relay, session = make_call(llm, parallel=True)
        await call.on_setup({"callSid": "CA1"})
        await call.on_prompt("Fine, I'll send the code to your new number.")
        texts = [s[1] for s in relay.sent if s[0] == "text"]
        i_thanks = texts.index(FINANCE_DIRECTOR.thanks_line)
        assert texts.index(COACH_BRIDGE) > i_thanks
        assert relay.sent[-1][0] == "end"
        session.close()

    asyncio.run(go())


def test_end_waits_for_the_debrief_to_be_spoken():
    async def go():
        llm = SlowLLM([], [])
        # 200 chars/s: the ~55-char debrief needs ~0.27 s before `end` may go out.
        call, relay, _ = make_call(llm, speech_chars_per_s=200, speech_pad_s=0)
        await call.on_setup({})
        relay.sent.clear()
        t0 = time.perf_counter()
        call.session.state.time_out()
        await call._finish()
        elapsed = time.perf_counter() - t0
        assert relay.sent[-1][0] == "end"
        assert elapsed >= 0.25

    asyncio.run(go())


def test_call_log_is_written_when_configured(tmp_path):
    async def go():
        call, _, _ = make_call(SlowLLM([], []), call_log_dir=str(tmp_path))
        await call.on_setup({"callSid": "CAlog"})
        await call.on_prompt("end simulation")
        data = (tmp_path / "CAlog.json").read_text()
        assert '"outcome": "stopped"' in data

    asyncio.run(go())


# -- scenario menu -------------------------------------------------------------------------

from pretexter.scenario import builtin  # noqa: E402
from pretexter.voice import MENU_RETRY, MenuItem, choice_from_speech, menu_text  # noqa: E402

MENU = (
    MenuItem("finance-director-mfa", "the finance director"),
    MenuItem("contractor-vpn", "the contractor"),
    MenuItem("fake-it-support", "a call from IT support"),
)


def make_menu_call():
    made = []

    def make_session(setup, key):
        made.append(key)
        return CallSession(builtin(key), 2, llm=SlowLLM([], []), parallel_analyst=False)

    relay = FakeRelay()
    call = PretexterCall(
        relay,
        make_session=make_session,
        menu=MENU,
        menu_settle_s=0.05,
        speech_chars_per_s=1e9,
        speech_pad_s=0,
        call_log_dir=None,
    )
    return call, relay, made


def test_menu_then_keypad_choice_starts_that_scenario():
    async def go():
        call, relay, made = make_menu_call()
        await call.on_setup({"callSid": "CA9"})
        assert relay.spoken() == menu_text(MENU) and call.session is None
        await call.on_prompt("hello?")  # speech that isn't a choice re-prompts
        assert MENU_RETRY.format(n=3) in relay.spoken()
        await call.on_dtmf("3")
        assert made == ["fake-it-support"]
        assert relay.sent[-1] == ("text", builtin("fake-it-support").opening_line, True)
        await call.on_dtmf("1")  # keypad after the choice is ignored
        assert made == ["fake-it-support"]

    asyncio.run(go())


def test_menu_accepts_spoken_choice_and_falls_back_to_first_on_silence():
    async def go():
        call, _, made = make_menu_call()
        await call.on_setup({})
        await call.on_prompt("number two please")
        assert made == ["contractor-vpn"]

        call, _, made = make_menu_call()
        await call.on_setup({})
        for _ in range(3):
            await call.on_silence()
        assert made == ["finance-director-mfa"]

    asyncio.run(go())


def test_choice_from_speech():
    assert choice_from_speech("Two.", 5) == 2
    assert choice_from_speech("the third one", 5) == 3
    assert choice_from_speech("5", 3) is None
    assert choice_from_speech("I want to hear them all", 5) is None


def test_keypress_interrupt_of_the_menu_is_not_a_barge_in():
    async def go():
        call, relay, made = make_menu_call()
        relay.interrupted = asyncio.Event()  # the core's barge-in flag
        await call.on_setup({})
        choice = asyncio.create_task(call.on_dtmf("2"))
        await asyncio.sleep(0.01)
        # Twilio stops the menu speech and reports it a few ms after the digit.
        relay.interrupted.set()
        await call.on_interrupt("Welcome to Pretexter. Choose", 5546)
        await choice
        assert made == ["contractor-vpn"]
        assert not relay.interrupted.is_set()
        assert relay.sent[-1] == ("text", builtin("contractor-vpn").opening_line, True)
        assert not any(m["role"] == "system" for m in call.session.messages)

    asyncio.run(go())
