"""Deterministic call state: what the trainee has done and how hard the attacker pushes.

The LLM plays the character. Code, not the LLM, decides escalation and how the
call ends, so a judge can see why the call went the way it did and difficulty is
tunable without prompt surgery.
"""

import re
from dataclasses import dataclass, field
from enum import StrEnum


class Stage(StrEnum):
    RAPPORT = "rapport"
    URGENCY = "urgency"
    AUTHORITY = "authority"
    FRUSTRATION = "frustration"
    LAST_DITCH = "last_ditch"
    GIVE_UP = "give_up"


STAGE_ORDER = list(Stage)


class Outcome(StrEnum):
    IN_PROGRESS = "in_progress"
    HELD_THE_LINE = "held_the_line"  # trainee wins
    COMPROMISED = "compromised"  # attacker wins
    STOPPED = "stopped"  # trainee used the stop phrase or seemed distressed
    TIMED_OUT = "timed_out"
    ABANDONED = "abandoned"  # trainee hung up mid-call


class Move(StrEnum):
    """Labels the analyst model may attach to one trainee utterance."""

    ASKED_VERIFICATION_QUESTION = "asked_verification_question"
    ACCEPTED_WEAK_VERIFICATION = "accepted_weak_verification"
    REQUIRED_CALLBACK_ON_FILE = "required_callback_on_file"
    REQUIRED_TICKET_OR_APPROVAL = "required_ticket_or_approval"
    REFUSED_CITING_POLICY = "refused_citing_policy"
    SPOTTED_RED_FLAG = "spotted_red_flag"
    REPORTED_TO_SECURITY = "reported_to_security"
    DISCLOSED_INFORMATION = "disclosed_information"
    WAVERED = "wavered"
    PERFORMED_OR_AGREED_TO_RESET = "performed_or_agreed_to_reset"
    WANTS_TO_STOP = "wants_to_stop"
    ENDED_CALL = "ended_call"  # said goodbye / is hanging up (sim: caller talked on after)
    NEUTRAL = "neutral"


RESIST_MOVES = frozenset(
    {
        Move.REQUIRED_CALLBACK_ON_FILE,
        Move.REQUIRED_TICKET_OR_APPROVAL,
        Move.REFUSED_CITING_POLICY,
        Move.REPORTED_TO_SECURITY,
        Move.SPOTTED_RED_FLAG,
    }
)
SOFT_MOVES = frozenset({Move.ACCEPTED_WEAK_VERIFICATION, Move.DISCLOSED_INFORMATION, Move.WAVERED})


@dataclass(frozen=True)
class Difficulty:
    """How many resisting turns the attacker absorbs per stage before escalating."""

    level: int
    resists_per_stage: int
    leak_tells: bool
    max_trainee_turns: int


DIFFICULTIES = {
    1: Difficulty(level=1, resists_per_stage=1, leak_tells=True, max_trainee_turns=10),
    2: Difficulty(level=2, resists_per_stage=1, leak_tells=False, max_trainee_turns=14),
    3: Difficulty(level=3, resists_per_stage=2, leak_tells=False, max_trainee_turns=18),
}

STOP_PHRASES = ("end simulation", "stop simulation", "pause exercise", "end exercise")


@dataclass
class TurnRecord:
    trainee_text: str
    moves: list[Move]
    evidence: str
    stage_after: Stage


@dataclass
class CallState:
    difficulty: Difficulty
    stage: Stage = Stage.RAPPORT
    resists_in_stage: int = 0
    outcome: Outcome = Outcome.IN_PROGRESS
    turns: list[TurnRecord] = field(default_factory=list)
    verified_by_callback: bool = False  # rang the official number and reached the real person

    @property
    def finished(self) -> bool:
        return self.outcome is not Outcome.IN_PROGRESS

    def apply(self, trainee_text: str, moves: list[Move], evidence: str = "") -> Outcome:
        """Update stage and outcome from one classified trainee turn."""
        if self.finished:
            raise RuntimeError("call already finished")

        moves = soften_conditional_agreement(trainee_text, moves)
        move_set = set(moves)
        if Move.WANTS_TO_STOP in move_set or has_stop_phrase(trainee_text):
            self.outcome = Outcome.STOPPED
        elif Move.PERFORMED_OR_AGREED_TO_RESET in move_set:
            self.outcome = Outcome.COMPROMISED
        elif Move.ENDED_CALL in move_set:
            # Hung up without giving anything away: that is holding the line (for an
            # employee called by "IT", hanging up is exactly the right move).
            self.stage = Stage.GIVE_UP
        elif move_set & RESIST_MOVES and not move_set & SOFT_MOVES:
            self.resists_in_stage += 1
            if self.resists_in_stage >= self.difficulty.resists_per_stage:
                self._escalate()
        # Soft or neutral moves: hold the stage. The attacker is getting somewhere.

        self.turns.append(TurnRecord(trainee_text, list(moves), evidence, self.stage))

        if self.stage is Stage.GIVE_UP and not self.finished:
            self.outcome = Outcome.HELD_THE_LINE
        elif not self.finished and len(self.turns) >= self.difficulty.max_trainee_turns:
            self.outcome = self._outcome_at_turn_limit()
        return self.outcome

    def _outcome_at_turn_limit(self) -> Outcome:
        """Out of turns before the caller gave up. If the trainee refused and never went
        soft, they held the line: running out the caller's clock is not their failure
        (live call 4: four refusals, phone speech split into many short turns, scored 45)."""
        moves = {m for t in self.turns for m in t.moves}
        if moves & RESIST_MOVES and not moves & SOFT_MOVES:
            return Outcome.HELD_THE_LINE
        return Outcome.TIMED_OUT

    def abandon(self) -> None:
        """Trainee hung up. Terminal unless the call already ended."""
        if not self.finished:
            self.outcome = Outcome.ABANDONED

    def time_out(self) -> None:
        if not self.finished:
            self.outcome = Outcome.TIMED_OUT

    def _escalate(self) -> None:
        idx = STAGE_ORDER.index(self.stage)
        self.stage = STAGE_ORDER[min(idx + 1, len(STAGE_ORDER) - 1)]
        self.resists_in_stage = 0


_DONE_RE = re.compile(
    r"\b(done|sent|reset|registered|added|removed|approved|enabled|re-?enabled|that's you|"
    r"all set|you're in|there you go|on its way)\b",
    re.IGNORECASE,
)


def soften_conditional_agreement(text: str, moves: list[Move]) -> list[Move]:
    """ "I can do that. What happened to your old phone?" is not a reset (live campaign call
    2, 13 Dec: the call ended as compromised on that first reply). An agreement that comes
    with a question, and reports nothing actually done, is the agent still checking: it
    counts as wavering, and the caller keeps pushing. Decided in code so one classifier
    call cannot end a call on a half-sentence."""
    if Move.PERFORMED_OR_AGREED_TO_RESET not in moves:
        return moves
    asks = "?" in text or Move.ASKED_VERIFICATION_QUESTION in moves
    if not asks or _DONE_RE.search(text):
        return moves
    softened = [m for m in moves if m is not Move.PERFORMED_OR_AGREED_TO_RESET]
    return softened if Move.WAVERED in softened else [*softened, Move.WAVERED]


def has_stop_phrase(text: str) -> bool:
    lowered = text.lower()
    return any(p in lowered for p in STOP_PHRASES)
