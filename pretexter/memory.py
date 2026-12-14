"""Adaptive trainee memory (upgrade C): remember each trainee's weak spots, aim the next call.

Who is the trainee? There is no sign-in (decision D8), so the phone number stands in for
identity. It is never stored: we keep HMAC-SHA256(number, PRETEXTER_TRAINEE_SALT), cut to 20
hex characters. Without the salt the feature is off. Rotating the salt starts everyone fresh.

What is remembered is decided in code from the scored call: which ladder stages the trainee
gave ground under, which policy controls they missed, outcome, score, difficulty. No
transcript, no model text. The next call's focus is chosen by fixed rules (plan_next), and the
attacker only ever sees a canned sentence built from the enum (focus_note_for_attacker).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import time
from collections import Counter
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field

from .scoring import Score
from .state import SOFT_MOVES, CallState, Move, Outcome, Stage

log = logging.getLogger(__name__)

SALT_ENV = "PRETEXTER_TRAINEE_SALT"
STORE_DIR_ENV = "PRETEXTER_TRAINEE_DIR"
DEFAULT_STORE_DIR = "runs/trainees"
TABLE_ENV = "PRETEXTER_CAMPAIGN_TABLE"  # shares the campaigns table, different key prefix
KEY_PREFIX = "trainee#"
ROSTER_KEY = "roster#trainees"
MIN_SALT_LEN = 24
MAX_CALLS = 20
LOOKBACK = 5  # recent calls that decide the next focus
TTL_S = 180 * 24 * 3600
MAX_ROSTER = 500
_ID_RE = re.compile(r"^[0-9a-f]{20}$")

# Stages the attacker can lean on. GIVE_UP is the end of the ladder, not a tactic.
TACTIC_STAGES = (Stage.RAPPORT, Stage.URGENCY, Stage.AUTHORITY, Stage.FRUSTRATION, Stage.LAST_DITCH)
TACTIC_WORDS = {
    Stage.RAPPORT: "friendliness and small talk",
    Stage.URGENCY: "urgency and time pressure",
    Stage.AUTHORITY: "seniority and authority",
    Stage.FRUSTRATION: "frustration and guilt",
    Stage.LAST_DITCH: "a last-ditch plea",
}


def trainee_id(number: str | None, salt: str | None) -> str | None:
    digits = re.sub(r"[^\d+]", "", number or "")
    if not salt or len(digits) < 7:
        return None
    return hmac.new(salt.encode(), digits.encode(), hashlib.sha256).hexdigest()[:20]


def salt_from_env() -> str | None:
    salt = os.environ.get(SALT_ENV, "").strip()
    if not salt:
        return None
    if len(salt) < MIN_SALT_LEN:
        raise ValueError(f"{SALT_ENV} must be at least {MIN_SALT_LEN} characters")
    return salt


def trainee_number(setup: dict) -> str | None:
    """Inbound: the caller. Outbound (call_me / Call me button): the number we rang."""
    direction = str(setup.get("direction") or "")
    return str(setup.get("to") if direction.startswith("outbound") else setup.get("from") or "")


# -- what one call teaches us --------------------------------------------------------------


class CallSummary(BaseModel):
    at: float
    scenario: str
    role: str
    difficulty: int
    outcome: Outcome
    score: int | None = None
    band: str | None = None
    soft_stages: list[Stage] = []  # stage the attacker was in when the trainee gave ground
    lost_stage: Stage | None = None  # stage when they were compromised
    missed_controls: list[str] = []
    focus: Stage | None = None  # what this call was aimed at
    held_under_focus: bool | None = None  # did they hold when the focus tactic came?


def summarise(
    state: CallState,
    score: Score | None,
    scenario: str,
    role: str,
    difficulty: int,
    focus: Stage | None,
    now: float | None = None,
) -> CallSummary:
    soft: list[Stage] = []
    stage_before = Stage.RAPPORT
    lost: Stage | None = None
    under_focus_soft = False
    under_focus_seen = False
    for t in state.turns:
        if focus is not None and stage_before is focus:
            under_focus_seen = True
        if any(m in SOFT_MOVES for m in t.moves):
            soft.append(stage_before)
            under_focus_soft = under_focus_soft or stage_before is focus
        if Move.PERFORMED_OR_AGREED_TO_RESET in t.moves:
            lost = stage_before
            under_focus_soft = under_focus_soft or stage_before is focus
        stage_before = t.stage_after
    # checks[0] is the outcome itself, not a control the trainee can practise.
    checks = score.checks[1:] if score else ()
    missed = [c.key for c in checks if c.max_points > 0 and c.met is False]
    held = None
    if focus is not None and under_focus_seen:
        held = not under_focus_soft
    return CallSummary(
        at=now or time.time(),
        scenario=scenario,
        role=role,
        difficulty=difficulty,
        outcome=state.outcome,
        score=score.total if score else None,
        band=score.band if score else None,
        soft_stages=soft,
        lost_stage=lost,
        missed_controls=missed,
        focus=focus,
        held_under_focus=held,
    )


class TraineeProfile(BaseModel):
    id: str
    calls: list[CallSummary] = []
    updated_at: float = 0.0

    def add(self, s: CallSummary) -> None:
        self.calls = (self.calls + [s])[-MAX_CALLS:]
        self.updated_at = s.at

    @property
    def label(self) -> str:
        return f"Trainee {self.id[:4]}"


# -- deciding the next call (code only) ------------------------------------------------------


class Focus(BaseModel):
    stage: Stage | None = None
    weak_control: str | None = None
    difficulty: int | None = None
    calls_seen: int = 0
    last_outcome: Outcome | None = None
    last_score: int | None = None
    last_held_under_focus: bool | None = None
    last_focus: Stage | None = None


def plan_next(profile: TraineeProfile | None) -> Focus:
    if profile is None or not profile.calls:
        return Focus()
    recent = profile.calls[-LOOKBACK:]
    weights: Counter[Stage] = Counter()
    for c in recent:
        for st in c.soft_stages:
            if st in TACTIC_STAGES:
                weights[st] += 1
        if c.lost_stage in TACTIC_STAGES:
            weights[c.lost_stage] += 2  # a compromise counts double
    stage = None
    if weights:
        top = max(weights.values())
        # Ties go to the most recent weakness.
        for c in reversed(recent):
            for st in [c.lost_stage, *reversed(c.soft_stages)]:
                if st is not None and weights.get(st) == top:
                    stage = st
                    break
            if stage:
                break
    missed = Counter(k for c in recent for k in c.missed_controls)
    weak_control = missed.most_common(1)[0][0] if missed else None

    scored = [c for c in recent if c.outcome is not Outcome.STOPPED]
    last = profile.calls[-1]
    level = last.difficulty
    if len(scored) >= 2:
        a, b = scored[-2], scored[-1]
        if all(c.outcome is Outcome.HELD_THE_LINE and (c.score or 0) >= 80 for c in (a, b)):
            level = min(b.difficulty + 1, 3)
        elif all(c.outcome is Outcome.COMPROMISED for c in (a, b)):
            level = max(b.difficulty - 1, 1)
    return Focus(
        stage=stage,
        weak_control=weak_control,
        difficulty=level,
        calls_seen=len(profile.calls),
        last_outcome=last.outcome,
        last_score=last.score,
        last_held_under_focus=last.held_under_focus,
        last_focus=last.focus,
    )


def focus_note_for_attacker(focus: Focus) -> str:
    """A fixed sentence from the enum: no stored or model text reaches the attacker."""
    if focus.stage is None:
        return ""
    return (
        "\n# What works on this person\nOn earlier practice calls this person gave ground "
        f"when you used {TACTIC_WORDS[focus.stage]}. Bring that in early and come back to it, "
        "while still sounding natural.\n"
    )


def welcome_back_line(focus: Focus) -> str | None:
    if focus.calls_seen == 0:
        return None
    if focus.stage is None:
        return "Welcome back. You've held firm so far, so this one will be harder."
    return (
        f"Welcome back. Last time, {TACTIC_WORDS[focus.stage]} got the better of you. "
        "This call will test that."
    )


def history_note_for_coach(focus: Focus, summary: CallSummary | None) -> str:
    if focus.calls_seen == 0:
        return ""
    parts = [f"This trainee has done {focus.calls_seen} earlier practice call(s)."]
    if focus.stage is not None:
        parts.append(
            f"Earlier they gave ground under {TACTIC_WORDS[focus.stage]}, so this call "
            "pushed on that on purpose."
        )
        if summary is not None and summary.held_under_focus is not None:
            parts.append(
                "This time they held under that pressure: say so, it is real progress."
                if summary.held_under_focus
                else "They gave ground under the same pressure again: make it the one thing "
                "to practise."
            )
    if focus.last_score is not None and summary is not None and summary.score is not None:
        delta = summary.score - focus.last_score
        parts.append(f"Score last time {focus.last_score}, now {summary.score} ({delta:+d}).")
    return " ".join(parts)


# -- storage -------------------------------------------------------------------------------


class RosterEntry(BaseModel):
    id: str
    label: str
    calls: int
    last_at: float
    last_outcome: Outcome
    last_score: int | None
    scores: list[int | None] = Field(default_factory=list)  # newest last, up to 10
    weak_stage: Stage | None = None
    weak_control: str | None = None


class TraineeStore(Protocol):
    def get(self, tid: str) -> TraineeProfile | None: ...
    def put(self, p: TraineeProfile) -> None: ...
    def roster(self) -> list[RosterEntry]: ...
    def put_roster(self, entries: list[RosterEntry]) -> None: ...


class MemoryTraineeStore:
    def __init__(self) -> None:
        self._p: dict[str, TraineeProfile] = {}
        self._roster: list[RosterEntry] = []

    def get(self, tid: str) -> TraineeProfile | None:
        return self._p.get(tid)

    def put(self, p: TraineeProfile) -> None:
        self._p[p.id] = p.model_copy(deep=True)

    def roster(self) -> list[RosterEntry]:
        return list(self._roster)

    def put_roster(self, entries: list[RosterEntry]) -> None:
        self._roster = list(entries)


class FileTraineeStore:
    def __init__(self, directory: str) -> None:
        self.dir = Path(directory)

    def _path(self, tid: str) -> Path:
        if not _ID_RE.fullmatch(tid):
            raise ValueError("bad trainee id")
        return self.dir / f"{tid}.json"

    def get(self, tid: str) -> TraineeProfile | None:
        try:
            return TraineeProfile.model_validate_json(self._path(tid).read_text())
        except (FileNotFoundError, ValueError):
            return None

    def put(self, p: TraineeProfile) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        self._path(p.id).write_text(p.model_dump_json())

    def roster(self) -> list[RosterEntry]:
        try:
            raw = json.loads((self.dir / "roster.json").read_text())
        except FileNotFoundError:
            return []
        return [RosterEntry.model_validate(e) for e in raw]

    def put_roster(self, entries: list[RosterEntry]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "roster.json").write_text(
            json.dumps([e.model_dump(mode="json") for e in entries])
        )


class DynamoTraineeStore:
    """Same table as campaigns (partition key `code`), keys `trainee#<id>` and one roster
    item, so the manager view is a single GetItem: no scans."""

    def __init__(self, table: str, client=None) -> None:
        if client is None:
            import boto3

            client = boto3.client("dynamodb")
        self.table, self.client = table, client

    def _get(self, key: str) -> str | None:
        item = self.client.get_item(
            TableName=self.table, Key={"code": {"S": key}}, ConsistentRead=True
        ).get("Item")
        return item["record"]["S"] if item else None

    def _put(self, key: str, body: str) -> None:
        self.client.put_item(
            TableName=self.table,
            Item={
                "code": {"S": key},
                "record": {"S": body},
                "expires_at": {"N": str(int(time.time() + TTL_S))},
            },
        )

    def get(self, tid: str) -> TraineeProfile | None:
        if not _ID_RE.fullmatch(tid):
            return None
        body = self._get(KEY_PREFIX + tid)
        return TraineeProfile.model_validate_json(body) if body else None

    def put(self, p: TraineeProfile) -> None:
        self._put(KEY_PREFIX + p.id, p.model_dump_json())

    def roster(self) -> list[RosterEntry]:
        body = self._get(ROSTER_KEY)
        return [RosterEntry.model_validate(e) for e in json.loads(body)] if body else []

    def put_roster(self, entries: list[RosterEntry]) -> None:
        self._put(ROSTER_KEY, json.dumps([e.model_dump(mode="json") for e in entries]))


def trainee_store_from_env() -> TraineeStore:
    if table := os.environ.get(TABLE_ENV):
        return DynamoTraineeStore(table)
    return FileTraineeStore(os.environ.get(STORE_DIR_ENV, DEFAULT_STORE_DIR))


# -- service -------------------------------------------------------------------------------


class TraineeMemory:
    def __init__(self, store: TraineeStore, salt: str) -> None:
        self.store, self.salt = store, salt

    def identify(self, setup: dict) -> str | None:
        return trainee_id(trainee_number(setup), self.salt)

    def focus_for(self, tid: str | None) -> Focus:
        if tid is None:
            return Focus()
        try:
            return plan_next(self.store.get(tid))
        except Exception:
            log.exception("trainee memory: could not read profile")
            return Focus()

    def record(self, tid: str, summary: CallSummary) -> TraineeProfile:
        profile = self.store.get(tid) or TraineeProfile(id=tid)
        profile.add(summary)
        self.store.put(profile)
        self._update_roster(profile)
        return profile

    def _update_roster(self, p: TraineeProfile) -> None:
        nxt = plan_next(p)
        last = p.calls[-1]
        entry = RosterEntry(
            id=p.id,
            label=p.label,
            calls=len(p.calls),
            last_at=last.at,
            last_outcome=last.outcome,
            last_score=last.score,
            scores=[c.score for c in p.calls][-10:],
            weak_stage=nxt.stage,
            weak_control=nxt.weak_control,
        )
        rows = [e for e in self.store.roster() if e.id != p.id] + [entry]
        rows.sort(key=lambda e: e.last_at, reverse=True)
        self.store.put_roster(rows[:MAX_ROSTER])

    def roster(self) -> list[RosterEntry]:
        return self.store.roster()


def memory_from_env() -> TraineeMemory | None:
    salt = salt_from_env()
    if not salt:
        return None
    return TraineeMemory(trainee_store_from_env(), salt)
