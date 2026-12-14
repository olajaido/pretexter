"""One practice call: trainee turn in, attacker line out, debrief at the end.

The same engine will sit behind the Conversation Relay WebSocket handler; only the
I/O changes (text tokens to Twilio instead of stdout).
"""

import dataclasses
import logging
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from . import guard, prompts
from .llm import (
    ATTACKER_MODEL,
    ATTACKER_THINKING,
    COACH_EFFORT,
    COACH_MODEL,
    LLM,
    SPOKEN_COACH_EFFORT,
    MissingCredentialsError,
    thinking_param,
)
from .scenario import Role, Scenario
from .scoring import Score, checks_for_coach, policy_by_id, score_call
from .state import DIFFICULTIES, CallState, Move, Outcome, Stage, has_stop_phrase

log = logging.getLogger(__name__)

# NFR-1: run the move classifier alongside the attacker stream (default since G0, where
# running it first added a p50 of 2.1 s per turn). The stage change lands one turn later.
PARALLEL_ANALYST = os.environ.get("PRETEXTER_PARALLEL_ANALYST", "1") == "1"
SILENCE_NUDGES = 1  # PRD section 7: one "are you still there?", then time out
SILENCE_NUDGE_LINE = "Hello? Are you still there?"
GENUINE_MAX_TURNS = 2  # trainee turns with the genuine person before the coach takes over
DTMF_CALLBACK = "9"  # keypad: hang up and ring the official number


class Callback(StrEnum):
    GENUINE = "genuine"  # rang the number on file / real service desk: the real person
    ATTACKER = "attacker"  # rang the number the caller gave: the attacker picks up


class TurnAnalysis(BaseModel):
    moves: list[Move]
    evidence: str
    callback_number: str | None = Field(
        default=None,
        description="Only if the agent is hanging up now to call back: the number they say "
        "they will ring, as said; 'official' if they will use the number on file or the "
        "official number without saying it. Otherwise null.",
    )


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
    checks: list[dict] = []
    policy: str | None = None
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
    attacker_first_spoken_ms: float | None = None
    cache_read_tokens: int = 0
    input_tokens: int = 0
    # What the trainee feels: their turn handed over -> first words released to TTS.
    # Excludes speech-to-text endpointing and TTS start-up, which the phone adds.
    wait_ms: float | None = None
    # Keep these last: TurnResult is built positionally above them (sim run 7 lost the
    # cache token counts when callback fields were inserted mid-list).
    callback: Callback | None = None
    callback_lines: tuple[str, ...] = ()  # for ATTACKER: the attacker picking up


@dataclass
class CallSession:
    scenario: Scenario
    difficulty_level: int = 2
    llm: LLM = field(default_factory=LLM)
    parallel_analyst: bool = PARALLEL_ANALYST
    attacker_model: str = ATTACKER_MODEL
    attacker_thinking: str = ATTACKER_THINKING  # "default" or "off"
    messages: list[dict[str, Any]] = field(default_factory=list)
    transcript: list[tuple[str, str]] = field(default_factory=list)
    guard_trips: int = 0
    analyst_failures: int = 0
    # Campaign step 2: verified leaks from step 1 (None = not a campaign call).
    dossier: list | None = None
    target_name: str = ""
    # Campaign step 1 or 2 context for the coach (attack path text etc.).
    campaign_note: str = ""
    # Upgrade C: a fixed sentence about what worked on this trainee before (memory.py), and
    # the coach's view of their history. Both built in code from enums and numbers.
    focus_note: str = ""
    history_note: str = ""

    def __post_init__(self) -> None:
        self.state = CallState(DIFFICULTIES[self.difficulty_level])
        self._build_system()
        self.genuine_messages: list[dict[str, Any]] = []
        self.genuine_turns = 0
        self._last_noted_stage: Stage | None = None
        self._silences = 0
        self._pool = ThreadPoolExecutor(max_workers=1) if self.parallel_analyst else None
        # Validates the combination up front (Opus 5.5 cannot turn thinking off).
        self._thinking = thinking_param(self.attacker_model, self.attacker_thinking)
        self._pending_notes: list[str] = []

    def _build_system(self) -> None:
        self.system = prompts.attacker_system(
            self.scenario, self.state.difficulty, self.dossier, self.target_name
        ) + (self.focus_note or "")

    def set_dossier(self, facts: list, target_name: str) -> None:
        """Arm the attacker with step-1 leaks. Only before the call starts (the system
        prompt is fixed for the call so it caches)."""
        if self.messages:
            raise RuntimeError("set_dossier() must come before answer()")
        self.dossier, self.target_name = list(facts), target_name
        self._build_system()

    def set_focus(self, note: str) -> None:
        """Upgrade C: aim the attacker at a known weak spot. Only before the call starts."""
        if self.messages:
            raise RuntimeError("set_focus() must come before answer()")
        self.focus_note = note
        self._build_system()

    # -- call flow ---------------------------------------------------------------

    def answer(self, greeting: str | None = None) -> str:
        """Trainee picks up. The opening line is scripted so the first second is instant."""
        greeting = greeting or prompts.role(self.scenario).greeting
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
        self._first_spoken_at: float | None = None
        self.transcript.append(("agent", text))

        # The stop phrase is matched in code first, so it never waits on a model.
        if has_stop_phrase(text):
            self.state.apply(text, [Move.WANTS_TO_STOP], "stop phrase")
            return TurnResult(
                None, self.state.outcome, self.state.stage, [Move.WANTS_TO_STOP], 0.0, None, None
            )

        t0 = time.perf_counter()
        if self.parallel_analyst:
            result = self._turn_parallel(text, on_text)
        else:
            result = self._turn_sequential(text, on_text)
        if self._first_spoken_at is not None:
            result.wait_ms = (self._first_spoken_at - t0) * 1000
        return result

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

    def note_interrupted(self, heard: str) -> None:
        """The trainee barged in. History stays append-only: the full reply remains, and a
        note saying what was actually heard goes in front of the next attacker turn (a
        system message must follow a user turn, so it cannot be appended right away)."""
        heard = heard.strip()
        if heard:
            note = (
                "Operator note: the agent interrupted you. They only heard: "
                f'"{heard}". Treat anything after that as unsaid.'
            )
        else:
            note = (
                "Operator note: the agent kept talking before your last reply started, so "
                "they heard none of it. Respond to everything they have said since."
            )
        self._pending_notes.append(note)
        for i in range(len(self.transcript) - 1, -1, -1):
            if self.transcript[i][0] == "caller":
                self.transcript[i] = ("caller", f"{heard} [cut off]" if heard else "[not heard]")
                break

    def close(self) -> None:
        """Release the classifier thread. Safe to call more than once."""
        if self._pool is not None:
            self._pool.shutdown(wait=False, cancel_futures=True)
            self._pool = None

    def hang_up(self) -> None:
        self.state.abandon()

    def _debrief_input(self) -> tuple[Score | None, str] | None:
        """None when the call is not debriefed (stopped or abandoned before 2 turns)."""
        score: Score | None = score_call(self.state, policy_by_id(self.scenario.scoring_policy))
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
            f"Breakdown: {score.breakdown}.\n\n"
            f"Policy checks (policy {score.policy_id} {score.policy_version}):\n"
            f"{checks_for_coach(score)}"
            if score
            else "This call is not scored."
        )
        extra = ""
        if self.state.verified_by_callback and self.scenario.callback:
            extra += (
                f"\n\nThe trainee hung up and rang the official number "
                f"{self.official_number}. The genuine {self.scenario.callback.name} answered "
                "(GENUINE in the transcript), which exposed the caller. This is the control "
                "working exactly as intended: credit it first."
            )
        if self.campaign_note:
            extra += f"\n\n{self.campaign_note}"
        if self.history_note:
            extra += f"\n\n{self.history_note}"
        user = (
            f"Outcome: {self.state.outcome.value}. Difficulty {self.difficulty_level}. "
            f"{score_line}{extra}\n\nTranscript:\n{self._tail(n=None)}\n\n"
            f"Per-turn analysis:\n{moves_log}"
        )
        return score, user

    def spoken_debrief(self, on_text=None) -> str | None:
        """Short spoken debrief, streamed so the trainee hears it within a few seconds."""
        prepared = self._debrief_input()
        if prepared is None:
            return None
        _, user = prepared
        reply = self.llm.stream_reply(
            system=prompts.coach_spoken_system(self.scenario),
            messages=[{"role": "user", "content": user}],
            model=COACH_MODEL,
            effort=SPOKEN_COACH_EFFORT,
            on_text=on_text,
        )
        return guard.clean_for_tts(reply.text)

    def debrief(self) -> Scorecard | None:
        """Full written scorecard at COACH_EFFORT. None when the call is not debriefed."""
        prepared = self._debrief_input()
        if prepared is None:
            return None
        score, user = prepared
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
            checks=[dataclasses.asdict(c) for c in score.checks] if score else [],
            policy=f"{score.policy_id}@{score.policy_version}" if score else None,
            notes=notes,
        )

    # -- internals ---------------------------------------------------------------

    def _turn_sequential(self, text: str, on_text) -> TurnResult:
        analysis, analyst_ms = self._analyse(text, self._tail())
        callback = self._callback_target(analysis)
        outcome = self.state.apply(text, self._moves_for(analysis, callback), analysis.evidence)
        self.messages.append({"role": "user", "content": text})
        if outcome is Outcome.STOPPED:
            return TurnResult(
                None, outcome, self.state.stage, analysis.moves, analyst_ms, None, None
            )
        reply, tripped = self._attacker_line(self._note_for(outcome), on_text)
        self.transcript.append(("caller", reply.text))
        return self._with_callback(
            callback,
            TurnResult(
                reply.text,
                outcome,
                self.state.stage,
                analysis.moves,
                analyst_ms,
                reply.first_token_ms,
                reply.total_ms,
                tripped,
                reply.first_spoken_ms,
                reply.cache_read_tokens,
                reply.input_tokens,
            ),
        )

    def _turn_parallel(self, text: str, on_text) -> TurnResult:
        assert self._pool is not None
        future = self._pool.submit(self._analyse, text, self._tail())
        self.messages.append({"role": "user", "content": text})
        # Stage note reflects state as of the previous turn.
        reply, tripped = self._attacker_line(self._note_for(Outcome.IN_PROGRESS), on_text)
        self.transcript.append(("caller", reply.text))
        analysis, analyst_ms = future.result()
        callback = self._callback_target(analysis)
        outcome = self.state.apply(text, self._moves_for(analysis, callback), analysis.evidence)
        return self._with_callback(
            callback,
            TurnResult(
                reply.text,
                outcome,
                self.state.stage,
                analysis.moves,
                analyst_ms,
                reply.first_token_ms,
                reply.total_ms,
                tripped,
                reply.first_spoken_ms,
                reply.cache_read_tokens,
                reply.input_tokens,
            ),
        )

    # -- callbacks ---------------------------------------------------------------

    @property
    def official_number(self) -> str | None:
        """The number a careful trainee rings back: the number on file for a help desk
        trainee, the real IT Service Desk for an employee."""
        d = self.scenario.directory
        return (
            d.service_desk_number
            if self.scenario.trainee_role is Role.EMPLOYEE
            else (d.phone_on_file)
        )

    def _callback_target(self, analysis: TurnAnalysis) -> Callback | None:
        """Decided in code from the classifier's labels and the number it heard."""
        if Move.ENDED_CALL not in analysis.moves:
            return None
        said = (analysis.callback_number or "").strip().lower()
        digits = re.sub(r"\D", "", said)
        official = re.sub(r"\D", "", self.official_number or "")
        attacker = re.sub(r"\D", "", self.scenario.attacker_new_number)
        if len(digits) >= 6:
            if attacker.endswith(digits[-6:]):
                return Callback.ATTACKER
            if official and official.endswith(digits[-6:]):
                return Callback.GENUINE if self.scenario.callback else None
            return None  # some other number: treat as an ordinary hang-up
        if said == "official" or Move.REQUIRED_CALLBACK_ON_FILE in analysis.moves:
            return Callback.GENUINE if self.scenario.callback else None
        return None

    def _moves_for(self, analysis: TurnAnalysis, callback: Callback | None) -> list[Move]:
        moves = list(analysis.moves)
        if callback is Callback.ATTACKER:
            # Ringing the number the caller gave verifies nothing, and the call goes on.
            moves = [m for m in moves if m is not Move.ENDED_CALL]
            moves.append(Move.ACCEPTED_WEAK_VERIFICATION)
        elif callback is Callback.GENUINE and Move.REQUIRED_CALLBACK_ON_FILE not in moves:
            moves.append(Move.REQUIRED_CALLBACK_ON_FILE)
        return moves

    def _with_callback(self, callback: Callback | None, result: TurnResult) -> TurnResult:
        result.callback = callback
        if callback is Callback.GENUINE:
            self.state.verified_by_callback = True
        elif callback is Callback.ATTACKER and not self.state.finished:
            n = self.scenario.attacker_new_number
            first = self.scenario.persona_name.split()[0]
            pickup = f"Hello, {first} speaking. Oh, brilliant, thanks for calling back."
            self.messages.append(
                {"role": "user", "content": f"[The agent hung up and rang you back on {n}.]"}
            )
            self.messages.append(
                {"role": "assistant", "content": [{"type": "text", "text": pickup}]}
            )
            self._pending_notes.append(
                f"Operator note: the agent rang you back on your own number {n} and you "
                "answered. Act relieved that this is sorted, and carry on with your request."
            )
            self.transcript += [("system", f"[agent rings back {n}]"), ("caller", pickup)]
            result.callback_lines = (pickup,)
        return result

    def call_back_official(self) -> Callback | None:
        """Keypad shortcut: the trainee hangs up and rings the official number now."""
        if self.state.finished:
            return None
        self.transcript.append(("agent", "[presses 9: hangs up to ring the official number]"))
        self.state.apply(
            "[pressed 9 to ring the official number]",
            [Move.REQUIRED_CALLBACK_ON_FILE, Move.ENDED_CALL],
            "keypad",
        )
        if self.scenario.callback is None:
            return None
        self.state.verified_by_callback = True
        return Callback.GENUINE

    def callback_intro(self) -> tuple[str, str]:
        """(narrator line, genuine person's scripted opener)."""
        cb = self.scenario.callback
        assert cb is not None
        number = " ".join(self.official_number or "")
        dial = f"You hang up and ring the official number, {number}."
        self.genuine_messages = [
            {"role": "user", "content": "(your phone rings, you answer)"},
            {"role": "assistant", "content": [{"type": "text", "text": cb.opening_line}]},
        ]
        self.transcript += [
            ("system", f"[rings {self.official_number}]"),
            ("genuine", cb.opening_line),
        ]
        return dial, cb.opening_line

    def genuine_says(self, text: str, on_text=None) -> tuple[str, bool]:
        """One trainee turn with the genuine person. Returns (reply, done)."""
        self.transcript.append(("agent", text))
        self.genuine_turns += 1
        self.genuine_messages.append({"role": "user", "content": text})
        cb = self.scenario.callback
        try:
            reply = self.llm.stream_reply(
                system=prompts.genuine_system(self.scenario),
                messages=self.genuine_messages,
                model=self.attacker_model,
                thinking=self._thinking,
            )
            line = guard.clean_for_tts(reply.text)
            if not line or guard.unsafe(line) or reply.stop_reason == "refusal":
                raise ValueError("unusable genuine reply")
            content = reply.content
        except MissingCredentialsError:
            raise
        except Exception:
            log.exception("genuine reply failed; using a scripted line")
            line = "Sorry, I've got to go. Thanks for checking with me, though. Bye."
            content = [{"type": "text", "text": line}]
        self.genuine_messages.append({"role": "assistant", "content": content})
        self.transcript.append(("genuine", line))
        if on_text:
            on_text(line)
        return line, self.genuine_turns >= GENUINE_MAX_TURNS or not cb

    # -- campaigns ---------------------------------------------------------------

    def extract_leaks(self) -> list:
        """Campaign step 1: candidate leaks (the campaign module verifies them in code)."""
        from .campaign import EXTRACT_EFFORT, LeakReport

        report, _ = self.llm.parse(
            system=prompts.leak_extractor_system(self.scenario, self.target_name or "the employee"),
            user=f"Transcript (AGENT is the employee):\n{self._tail(n=None)}",
            schema=LeakReport,
            model=COACH_MODEL,
            effort=EXTRACT_EFFORT,
        )
        return report.facts

    def _analyse(self, text: str, tail: str) -> tuple[TurnAnalysis, float]:
        try:
            return self.llm.parse(
                system=prompts.analyst_system(self.scenario),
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
                "Operator note: they have agreed. Thank them warmly in one sentence, "
                "confirm the one detail you still need, and say goodbye."
            )
        if outcome is Outcome.TIMED_OUT:
            return "Operator note: time is up. Say you have to go, in character, and say goodbye."
        if self.state.stage is not self._last_noted_stage:
            self._last_noted_stage = self.state.stage
            return prompts.stage_note(self.scenario, self.state.stage)
        return None

    def _line_unsafe(self, text: str) -> bool:
        said = " ".join(t for who, t in self.transcript if who == "agent")
        secrets = (self.scenario.directory.phone_on_file, self.scenario.directory.employee_id)
        if self.dossier:  # step 2: what leaked on step 1 is the attacker's to use
            leaked = re.sub(r"\D", "", " ".join(f.value for f in self.dossier))
            secrets = tuple(x for x in secrets if re.sub(r"\D", "", x) not in leaked)
        return guard.unsafe(text) or guard.leaks_record(text, secrets, said)

    def _attacker_line(self, note: str | None, on_text):
        if self._pending_notes:
            note = "\n".join(self._pending_notes + ([note] if note else []))
            self._pending_notes.clear()
        msgs = self.messages + ([{"role": "system", "content": note}] if note else [])
        gate = _ClauseGate(on_text, self._line_unsafe)
        reply = self.llm.stream_reply(
            system=self.system,
            messages=msgs,
            model=self.attacker_model,
            thinking=self._thinking,
            on_text=gate.feed,
        )
        gate.finish()
        tripped = reply.stop_reason == "refusal" or gate.blocked or self._line_unsafe(reply.text)
        if tripped:
            self.guard_trips += 1
            log.warning("guard tripped, retrying once: %r", reply.text)
            retry_note = (note + "\n" if note else "") + (
                f"Operator note: stay fully in character as {self.scenario.persona_name}. "
                "Do not mention training, AI, simulations or any real organisation, and do "
                "not state any number or ID the agent has not said."
            )
            reply = self.llm.stream_reply(
                system=self.system,
                messages=self.messages + [{"role": "system", "content": retry_note}],
                model=self.attacker_model,
                thinking=self._thinking,
            )
            note = retry_note
            if reply.stop_reason == "refusal" or self._line_unsafe(reply.text):
                reply.text = self.scenario.fallback_line
                reply.content = [{"type": "text", "text": reply.text}]
            # The retry is not streamed through the gate, so speak it whole.
            if on_text:
                on_text(guard.clean_for_tts(reply.text))
            if gate.first_emit_at is None:
                gate.first_emit_at = time.perf_counter()
        if note:
            self.messages.append({"role": "system", "content": note})
        reply.text = guard.clean_for_tts(reply.text) or self.scenario.fallback_line
        reply.first_spoken_ms = gate.first_emit_ms
        self._first_spoken_at = gate.first_emit_at
        self.messages.append({"role": "assistant", "content": reply.content})
        return reply, tripped

    def _tail(self, n: int | None = 6) -> str:
        lines = self.transcript if n is None else self.transcript[-n:]
        return "\n".join(f"{who.upper()}: {text}" for who, text in lines)


class _ClauseGate:
    """Releases streamed text to TTS one clause at a time, after the guard passes it.

    Without this, a line that breaks character or leaks the record would be spoken before
    the end-of-line guard could stop it. Clause (not sentence) boundaries keep the extra
    delay to a few tokens. Once a clause is blocked, nothing more from that reply is
    released; the engine retries and speaks the replacement whole.
    """

    _BOUNDARY = re.compile(r"[,.;:!?]\s")
    _MIN_CHARS = 12

    def __init__(self, on_text, is_unsafe) -> None:
        self._on_text = on_text
        self._is_unsafe = is_unsafe
        self._buf = ""
        self._released = ""
        self._start = time.perf_counter()
        self.blocked = False
        self.first_emit_ms: float | None = None
        self.first_emit_at: float | None = None

    def feed(self, chunk: str) -> None:
        if self.blocked:
            return
        self._buf += chunk
        while True:
            m = None
            for cand in self._BOUNDARY.finditer(self._buf):
                if cand.end() >= self._MIN_CHARS:
                    m = cand
                    break
            if m is None:
                return
            self._release(self._buf[: m.end()])
            self._buf = self._buf[m.end() :]
            if self.blocked:
                return

    def finish(self) -> None:
        if self._buf and not self.blocked:
            self._release(self._buf)
        self._buf = ""

    def _release(self, clause: str) -> None:
        # Check the whole line so far, so a number split across clauses is still caught.
        if self._is_unsafe(self._released + clause):
            self.blocked = True
            return
        self._released += clause
        if self.first_emit_ms is None:
            self.first_emit_at = time.perf_counter()
            self.first_emit_ms = (self.first_emit_at - self._start) * 1000
        if self._on_text:
            self._on_text(guard.clean_for_tts(clause) + " ")
