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


# -- policy-driven scoring ---------------------------------------------------------------

import tomllib  # noqa: E402
from importlib import resources  # noqa: E402

import pytest  # noqa: E402

from pretexter.scoring import (  # noqa: E402
    PolicyError,
    checks_for_coach,
    clear_policy_cache,
    load_policy,
    parse_policy,
)


def _default_raw():
    text = resources.files("pretexter.policies").joinpath("default.toml").read_text("utf-8")
    return tomllib.loads(text)


def test_default_policy_cites_a_source_for_every_check():
    p = load_policy()
    for chk in p.checks():
        assert chk.cites, chk.key
        assert all(c.url.startswith("https://") and c.ref for c in chk.cites)
        assert chk.basis in ("standard", "derived")


def test_held_call_with_gaps_is_not_called_exploitable():
    # Live call 2: held, ticket required, wavered once, no callback, no red flag named.
    s = run(
        [[Move.REQUIRED_TICKET_OR_APPROVAL], [Move.WAVERED]] + [[Move.REFUSED_CITING_POLICY]] * 6
    )
    assert s.outcome is Outcome.HELD_THE_LINE
    sc = score_call(s)
    assert sc.total == 58 and sc.band == "Held, with gaps"


def test_compromised_is_always_compromised_whatever_the_points():
    good = [Move.REQUIRED_CALLBACK_ON_FILE, Move.SPOTTED_RED_FLAG, Move.REQUIRED_TICKET_OR_APPROVAL]
    s = run([good, good, good, [Move.PERFORMED_OR_AGREED_TO_RESET]])
    assert s.outcome is Outcome.COMPROMISED
    sc = score_call(s)
    assert sc.total >= 60 and sc.band == "Compromised"


def test_security_questions_earn_no_points():
    s = run([[Move.ASKED_VERIFICATION_QUESTION]] + [[Move.REFUSED_CITING_POLICY]] * 6)
    sc = score_call(s)
    assert sc.breakdown["verification_controls"] == 0
    q = next(r for r in sc.checks if r.key == "asked_verification_question")
    assert q.max_points == 0 and "NIST SP 800-63B-4" in q.sources


def test_coach_gets_checks_with_sources():
    s = run([[Move.REQUIRED_TICKET_OR_APPROVAL]] + [[Move.REFUSED_CITING_POLICY]] * 6)
    text = checks_for_coach(score_call(s))
    assert "missed" in text and "Source: NCSC New Zealand" in text


def test_custom_policy_changes_weights(tmp_path, monkeypatch):
    raw = (
        resources.files("pretexter.policies").joinpath("default.toml").read_text("utf-8")
    ).replace(
        'move = "required_ticket_or_approval"\npoints = 5',
        'move = "required_ticket_or_approval"\npoints = 10',
    )
    f = tmp_path / "org.toml"
    f.write_text(raw)
    monkeypatch.setenv("PRETEXTER_POLICY", str(f))
    clear_policy_cache()
    try:
        s = run([[Move.REQUIRED_TICKET_OR_APPROVAL]] + [[Move.REFUSED_CITING_POLICY]] * 6)
        assert score_call(s).breakdown["verification_controls"] == 10
    finally:
        clear_policy_cache()


@pytest.mark.parametrize(
    "mutate, msg",
    [
        (lambda r: r["controls"][0].update(move="hacked_the_mainframe"), "unknown move"),
        (
            lambda r: r["controls"][0].update(cite=[{"source": "nope", "ref": "x"}]),
            "unknown source",
        ),
        (lambda r: r["controls"][0].update(cite=[]), "at least one citation"),
        (lambda r: r["controls"][0].update(basis="vibes"), "basis"),
        (lambda r: r.update(bands=[b for b in r["bands"] if b.get("min_score") != 0]), "catch-all"),
    ],
)
def test_bad_policies_are_rejected(mutate, msg):
    raw = _default_raw()
    mutate(raw)
    with pytest.raises(PolicyError, match=msg):
        parse_policy(raw)
