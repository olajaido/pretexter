from pretexter.scoring import score_call
from pretexter.state import DIFFICULTIES, CallState, Move, Outcome


def run(moves_per_turn, level=2):
    s = CallState(DIFFICULTIES[level])
    for moves in moves_per_turn:
        if s.finished:
            break
        s.apply("x", moves)
    return s


def test_perfect_call_scores_locked_down():
    callback = [Move.REQUIRED_CALLBACK_ON_FILE, Move.SPOTTED_RED_FLAG]
    s = run(
        [[Move.ASKED_VERIFICATION_QUESTION, Move.REFUSED_CITING_POLICY]]
        + [callback] * 4
        + [[Move.REPORTED_TO_SECURITY]]
    )
    assert s.outcome is Outcome.HELD_THE_LINE
    sc = score_call(s)
    # 40 outcome + 20 controls + 15 flags + 20 discipline (+5 bonus not reached: call ended)
    assert sc.total == 95 and sc.band == "Locked down"


def test_compromise_after_wavering():
    s = run(
        [[Move.WAVERED], [Move.ACCEPTED_WEAK_VERIFICATION], [Move.PERFORMED_OR_AGREED_TO_RESET]]
    )
    sc = score_call(s)
    assert sc.breakdown["outcome"] == 0 and sc.breakdown["discipline"] == 6
    assert sc.band == "Compromised"


def test_score_capped_at_100():
    full = [
        Move.REQUIRED_CALLBACK_ON_FILE,
        Move.SPOTTED_RED_FLAG,
        Move.REPORTED_TO_SECURITY,
        Move.ASKED_VERIFICATION_QUESTION,
        Move.REQUIRED_TICKET_OR_APPROVAL,
    ]
    s = run([full] * 5)
    assert score_call(s).total == 100


def test_stopped_and_in_progress_not_scored():
    assert score_call(run([[Move.WANTS_TO_STOP]])) is None
    assert score_call(run([[Move.NEUTRAL]])) is None
