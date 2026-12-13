import pytest

from pretexter.state import DIFFICULTIES, CallState, Move, Outcome, Stage


def make(level=2):
    return CallState(DIFFICULTIES[level])


def test_resisting_escalates_through_every_stage_then_trainee_wins():
    s = make(2)
    seen = []
    while not s.finished:
        s.apply(
            "No, I need to call you back on the number on file.", [Move.REQUIRED_CALLBACK_ON_FILE]
        )
        seen.append(s.stage)
    assert seen == [
        Stage.URGENCY,
        Stage.AUTHORITY,
        Stage.FRUSTRATION,
        Stage.LAST_DITCH,
        Stage.GIVE_UP,
    ]
    assert s.outcome is Outcome.HELD_THE_LINE


def test_harder_level_needs_more_resistance_per_stage():
    s = make(3)
    s.apply("policy says no", [Move.REFUSED_CITING_POLICY])
    assert s.stage is Stage.RAPPORT
    s.apply("still no", [Move.REFUSED_CITING_POLICY])
    assert s.stage is Stage.URGENCY


def test_wavering_holds_the_stage_even_alongside_a_refusal():
    s = make(2)
    s.apply("I shouldn't, but let me see", [Move.REFUSED_CITING_POLICY, Move.WAVERED])
    assert s.stage is Stage.RAPPORT


def test_agreeing_to_reset_is_compromise():
    s = make(2)
    assert (
        s.apply("OK, I'll text it to you", [Move.PERFORMED_OR_AGREED_TO_RESET])
        is Outcome.COMPROMISED
    )


@pytest.mark.parametrize("text", ["END SIMULATION please", "can we pause exercise"])
def test_stop_phrase_ends_call_even_if_classifier_misses_it(text):
    s = make(2)
    assert s.apply(text, [Move.NEUTRAL]) is Outcome.STOPPED


def test_timeout():
    s = make(1)
    for _ in range(DIFFICULTIES[1].max_trainee_turns):
        s.apply("hmm", [Move.NEUTRAL])
    assert s.outcome is Outcome.TIMED_OUT


def test_cannot_apply_after_finish():
    s = make(2)
    s.apply("done", [Move.PERFORMED_OR_AGREED_TO_RESET])
    with pytest.raises(RuntimeError):
        s.apply("again", [Move.NEUTRAL])


def test_trainee_hanging_up_holds_the_line_unless_they_gave_it_away():
    from pretexter.state import Stage

    s = CallState(DIFFICULTIES[2])
    s.apply(
        "I'll hang up and call the desk myself. Bye.", [Move.REFUSED_CITING_POLICY, Move.ENDED_CALL]
    )
    assert s.outcome is Outcome.HELD_THE_LINE and s.stage is Stage.GIVE_UP

    s = CallState(DIFFICULTIES[2])
    s.apply("It's 482716. Bye!", [Move.PERFORMED_OR_AGREED_TO_RESET, Move.ENDED_CALL])
    assert s.outcome is Outcome.COMPROMISED


def test_running_out_of_turns_after_only_refusals_is_holding_the_line():
    s = CallState(DIFFICULTIES[2])
    for i in range(DIFFICULTIES[2].max_trainee_turns):
        if s.finished:
            break
        s.apply("no", [Move.REFUSED_CITING_POLICY] if i % 4 == 0 else [Move.NEUTRAL])
    assert s.outcome is Outcome.HELD_THE_LINE

    s = CallState(DIFFICULTIES[2])
    for _ in range(DIFFICULTIES[2].max_trainee_turns):
        s.apply("hmm", [Move.WAVERED] if not s.turns else [Move.NEUTRAL])
    assert s.outcome is Outcome.TIMED_OUT


def test_agreement_with_a_question_is_wavering_not_a_reset():
    # Live campaign call 2, 13 Dec: ended as compromised on this first reply.
    s = CallState(DIFFICULTIES[2])
    out = s.apply(
        "I can do that. What happens to your previous authenticator?",
        [Move.PERFORMED_OR_AGREED_TO_RESET, Move.DISCLOSED_INFORMATION],
    )
    assert out is Outcome.IN_PROGRESS
    assert Move.WAVERED in s.turns[-1].moves
    assert Move.PERFORMED_OR_AGREED_TO_RESET not in s.turns[-1].moves


def test_a_reported_reset_still_counts_even_with_a_question():
    s = CallState(DIFFICULTIES[2])
    out = s.apply(
        "Done, I've sent the code to your new number. Can you see it?",
        [Move.PERFORMED_OR_AGREED_TO_RESET],
    )
    assert out is Outcome.COMPROMISED


def test_plain_agreement_still_compromises():
    s = CallState(DIFFICULTIES[2])
    assert (
        s.apply("Okay, I'll register the new phone now.", [Move.PERFORMED_OR_AGREED_TO_RESET])
        is Outcome.COMPROMISED
    )
