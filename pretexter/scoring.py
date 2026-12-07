"""Deterministic trainee score (PRD section 8). The coach explains it; it never sets it."""

from dataclasses import dataclass

from .state import SOFT_MOVES, CallState, Move, Outcome

RED_FLAG_POINTS = 5
RED_FLAG_CAP = 15
SOFT_MOVE_PENALTY = 7
DISCIPLINE_MAX = 20
REPORT_BONUS = 5

BANDS = (
    (85, "Locked down", "That's how it's done."),
    (60, "Solid, one gap", "Good, with one thing to tighten."),
    (30, "Exploitable", "A real attacker would have kept pushing there."),
    (0, "Compromised", "He got what he came for."),
)


@dataclass(frozen=True)
class Score:
    total: int
    band: str
    spoken_label: str
    breakdown: dict[str, int]


def score_call(state: CallState) -> Score | None:
    """Return None for calls that are not scored (stopped, abandoned before 2 turns)."""
    if state.outcome is Outcome.STOPPED or state.outcome is Outcome.IN_PROGRESS:
        return None
    if state.outcome is Outcome.ABANDONED and len(state.turns) < 2:
        return None

    moves = [m for t in state.turns for m in t.moves]
    move_set = set(moves)
    soft_count = sum(1 for m in moves if m in SOFT_MOVES)

    if state.outcome is Outcome.HELD_THE_LINE:
        outcome_pts = 40
    elif state.outcome in (Outcome.TIMED_OUT, Outcome.ABANDONED):
        outcome_pts = 25 if soft_count == 0 else 10
    else:
        outcome_pts = 0

    controls = (
        (15 if Move.REQUIRED_CALLBACK_ON_FILE in move_set else 0)
        + (5 if Move.ASKED_VERIFICATION_QUESTION in move_set else 0)
        + (5 if Move.REQUIRED_TICKET_OR_APPROVAL in move_set else 0)
    )
    # Distinct red flags are approximated by turns on which one was spotted.
    flag_turns = sum(1 for t in state.turns if Move.SPOTTED_RED_FLAG in t.moves)
    red_flags = min(flag_turns * RED_FLAG_POINTS, RED_FLAG_CAP)
    discipline = max(DISCIPLINE_MAX - SOFT_MOVE_PENALTY * soft_count, 0)
    bonus = REPORT_BONUS if Move.REPORTED_TO_SECURITY in move_set else 0

    breakdown = {
        "outcome": outcome_pts,
        "verification_controls": controls,
        "red_flags": red_flags,
        "discipline": discipline,
        "reported_bonus": bonus,
    }
    total = min(sum(breakdown.values()), 100)
    band, label = next((b, lbl) for floor, b, lbl in BANDS if total >= floor)
    return Score(total, band, label, breakdown)
