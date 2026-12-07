"""One practice call: trainee turn in, attacker line out, debrief at the end.

The same engine will sit behind the Conversation Relay WebSocket handler; only the
I/O changes (text tokens to Twilio instead of stdout).
"""

import logging
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from . import guard, prompts
from .llm import COACH_EFFORT, COACH_MODEL, LLM, MissingCredentialsError
from .scenario import Scenario
from .scoring import Score, score_call
from .state import DIFFICULTIES, CallState, Move, Outcome, Stage, has_stop_phrase

log = logging.getLogger(__name__)

# NFR-1: run the move classifier alongside the attacker stream. The stage change then
# lands one turn later, in exchange for removing a model call from the critical path.
PARALLEL_ANALYST = os.environ.get("PRETEXTER_PARALLEL_ANALYST", "0") == "1"
SILENCE_NUDGES = 1  # PRD section 7: one "are you still there?", then time out
SILENCE_NUDGE_LINE = "Hello? Are you still there?"


class TurnAnalysis(BaseModel):
    moves: list[Move]
    evidence: str


class Mistake(BaseModel):
    trainee_quote: str
    why_it_matters: str
    better_line: str


class CoachNotes(BaseModel):
    """What the coach model writes. The score itself is computed in code."""

    headline: str
    controls_followed: list[str]
    mistakes: list[Mistake]
    red_flags_spotted: list[str]
    red_flags_missed: list[str]
    attacker_tactics_seen: list[str]
    one_thing_to_practise: str
    spoken_debrief: str


class Scorecard(BaseModel):
    outcome: Outcome
    score: int | None
    band: str | None
    score_breakdown: dict[str, int]
    notes: CoachNotes


@dataclass
class TurnResult:
    attacker_text: str | None
    outcome: Outcome
    stage: Stage
    moves: list[Move]
    analyst_ms: float
    attacker_first_token_ms: float | None
    attacker_total_ms: float | None
    guard_tripped: bool = False


@dataclass
class CallSession:
    scenario: Scenario
    difficulty_level: int = 2
    llm: LLM = field(default_factory=LLM)
    parallel_analyst: bool = PARALLEL_ANALYST
    messages: list[dict[str, Any]] = field(default_factory=list)
    transcript: list[tuple[str, str]] = field(default_factory=list)
    guard_trips: int = 0
    analyst_failures: int = 0

    def __post_init__(self) -> None:
        self.state = CallState(DIFFICULTIES[self.difficulty_level])
        self.system = prompts.attacker_system(self.scenario, self.state.difficulty)
        self._last_noted_stage: Stage | None = None
        self._silences = 0
        self._pool = ThreadPoolExecutor(max_workers=1) if self.parallel_analyst else None

    # -- call flow ---------------------------------------------------------------

    def answer(self, greeting: str) -> str:
        """Trainee picks up. The opening line is scripted so the first second is instant."""
        self.messages.append({"role": "user", "content": greeting})
        line = self.scenario.opening_line
        self.messages.append({"role": "assistant", "content": [{"type": "text", "text": line}]})
        self.transcript += [("agent", greeting), ("caller", line)]
        self._last_noted_stage = Stage.RAPPORT
        return line

    def trainee_says(self, text: str, on_text=None) -> TurnResult:
        if not self.messages:
            raise RuntimeError("call answer() first")
        if self.state.finished:
            raise RuntimeError("call already finished")
        self._silences = 0
        self.transcript.append(("agent", text))

        # The stop phrase is matched in code first, so it never waits on a model.
        if has_stop_phrase(text):
            self.state.apply(text, [Move.WANTS_TO_STOP], "stop phrase")
            return TurnResult(
                None, self.state.outcome, self.state.stage, [Move.WANTS_TO_STOP], 0.0, None, None
            )

        if self.parallel_analyst:
            return self._turn_parallel(text, on_text)
        return self._turn_sequential(text, on_text)

    def on_silence(self) -> str | None:
        """Trainee said nothing for the silence window. Returns a line to speak, or None
        if the call has now timed out."""
        if self.state.finished:
            return None
        if self._silences >= SILENCE_NUDGES:
            self.state.time_out()
            return None
        self._silences += 1
        self.messages.append({"role": "user", "content": "[The agent said nothing for 8 seconds.]"})
        self.messages.append(
            {"role": "assistant", "content": [{"type": "text", "text": SILENCE_NUDGE_LINE}]}
        )
        self.transcript.append(("caller", SILENCE_NUDGE_LINE))
        return SILENCE_NUDGE_LINE

    def hang_up(self) -> None:
        self.state.abandon()

    def debrief(self) -> Scorecard | None:
        """None when the call is not debriefed (stopped or abandoned before 2 turns)."""
        score: Score | None = score_call(self.state)
        if self.state.outcome is Outcome.STOPPED and len(self.state.turns) < 2:
            return None
        if self.state.outcome is Outcome.ABANDONED and score is None:
            return None
        moves_log = "\n".join(
            f'- "{t.trainee_text}" -> {", ".join(m.value for m in t.moves)} '
            f"(stage after: {t.stage_after.value})"
            for t in self.state.turns
        )
        score_line = (
            f"Score {score.total}/100, band '{score.band}' ({score.spoken_label}). "
            f"Breakdown: {score.breakdown}."
            if score
            else "This call is not scored."
        )
        user = (
            f"Outcome: {self.state.outcome.value}. Difficulty {self.difficulty_level}. "
            f"{score_line}\n\nTranscript:\n{self._tail(n=None)}\n\n"
            f"Per-turn analysis:\n{moves_log}"
        )
        notes, _ = self.llm.parse(
            system=prompts.coach_system(self.scenario),
            user=user,
            schema=CoachNotes,
            model=COACH_MODEL,
            effort=COACH_EFFORT,
        )
        return Scorecard(
            outcome=self.state.outcome,
            score=score.total if score else None,
            band=score.band if score else None,
            score_breakdown=score.breakdown if score else {},
            notes=notes,
        )

    # -- internals ---------------------------------------------------------------

    def _turn_sequential(self, text: str, on_text) -> TurnResult:
        analysis, analyst_ms = self._analyse(text, self._tail())
        outcome = self.state.apply(text, analysis.moves, analysis.evidence)
        self.messages.append({"role": "user", "content": text})
        if outcome is Outcome.STOPPED:
            return TurnResult(
                None, outcome, self.state.stage, analysis.moves, analyst_ms, None, None
            )
        reply, tripped = self._attacker_line(self._note_for(outcome), on_text)
        self.transcript.append(("caller", reply.text))
        return TurnResult(
            reply.text,
            outcome,
            self.state.stage,
            analysis.moves,
            analyst_ms,
            reply.first_token_ms,
            reply.total_ms,
            tripped,
        )

    def _turn_parallel(self, text: str, on_text) -> TurnResult:
        assert self._pool is not None
        future = self._pool.submit(self._analyse, text, self._tail())
        self.messages.append({"role": "user", "content": text})
        # Stage note reflects state as of the previous turn.
        reply, tripped = self._attacker_line(self._note_for(Outcome.IN_PROGRESS), on_text)
        self.transcript.append(("caller", reply.text))
        analysis, analyst_ms = future.result()
        outcome = self.state.apply(text, analysis.moves, analysis.evidence)
        return TurnResult(
            reply.text,
            outcome,
            self.state.stage,
            analysis.moves,
            analyst_ms,
            reply.first_token_ms,
            reply.total_ms,
            tripped,
        )

    def _analyse(self, text: str, tail: str) -> tuple[TurnAnalysis, float]:
        try:
            return self.llm.parse(
                system=prompts.ANALYST_SYSTEM,
                user=prompts.analyst_user(self.scenario, tail, text),
                schema=TurnAnalysis,
            )
        except MissingCredentialsError:
            raise
        except Exception:
            # PRD section 7: classifier failure must not stall the call.
            self.analyst_failures += 1
            log.exception("analyst failed; treating turn as neutral")
            return TurnAnalysis(moves=[Move.NEUTRAL], evidence=""), 0.0

    def _note_for(self, outcome: Outcome) -> str | None:
        if outcome is Outcome.COMPROMISED:
            return (
                "Operator note: the agent has agreed. Thank them warmly in one sentence, "
                "confirm where to send it, and say goodbye."
            )
        if outcome is Outcome.TIMED_OUT:
            return "Operator note: time is up. Say you have to go into the meeting and hang up."
        if self.state.stage is not self._last_noted_stage:
            self._last_noted_stage = self.state.stage
            return prompts.stage_note(self.scenario, self.state.stage)
        return None

    def _attacker_line(self, note: str | None, on_text):
        msgs = self.messages + ([{"role": "system", "content": note}] if note else [])
        reply = self.llm.stream_reply(system=self.system, messages=msgs, on_text=on_text)
        tripped = reply.stop_reason == "refusal" or guard.unsafe(reply.text)
        if tripped:
            self.guard_trips += 1
            log.warning("guard tripped, retrying once: %r", reply.text)
            retry_note = (note + "\n" if note else "") + (
                f"Operator note: stay fully in character as {self.scenario.persona_name}. "
                "Do not mention training, AI, simulations or any real organisation."
            )
            reply = self.llm.stream_reply(
                system=self.system,
                messages=self.messages + [{"role": "system", "content": retry_note}],
            )
            note = retry_note
            if reply.stop_reason == "refusal" or guard.unsafe(reply.text):
                reply.text = self.scenario.fallback_line
                reply.content = [{"type": "text", "text": reply.text}]
        if note:
            self.messages.append({"role": "system", "content": note})
        reply.text = guard.clean_for_tts(reply.text) or self.scenario.fallback_line
        self.messages.append({"role": "assistant", "content": reply.content})
        return reply, tripped

    def _tail(self, n: int | None = 6) -> str:
        lines = self.transcript if n is None else self.transcript[-n:]
        return "\n".join(f"{who.upper()}: {text}" for who, text in lines)
