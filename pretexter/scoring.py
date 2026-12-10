"""Deterministic trainee score. The coach explains it; it never sets it.

What is scored, the points, the bands and the citations behind each check come from a
policy file (pretexter/policies/default.toml, or PRETEXTER_POLICY). See docs/scoring.md.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from pathlib import Path

from .state import CallState, Move, Outcome

POLICY_ENV = "PRETEXTER_POLICY"


class PolicyError(ValueError):
    pass


@dataclass(frozen=True)
class Citation:
    short: str
    title: str
    url: str
    ref: str

    def spoken(self) -> str:
        return self.short


@dataclass(frozen=True)
class Check:
    key: str
    check: str
    basis: str
    max_points: int
    cites: tuple[Citation, ...]


@dataclass(frozen=True)
class Band:
    name: str
    spoken: str
    min_score: int | None
    outcome: Outcome | None


@dataclass(frozen=True)
class Policy:
    id: str
    version: str
    title: str
    raw: dict
    outcome_check: Check
    controls: dict[Move, Check]
    control_points: dict[Move, int]
    red_flags: Check
    red_flag_move: Move
    red_flag_points: int
    red_flag_cap: int
    discipline: Check
    discipline_max: int
    soft_penalty: int
    soft_moves: frozenset[Move]
    report: Check
    report_move: Move
    report_points: int
    bands: tuple[Band, ...]

    def checks(self) -> list[Check]:
        return [
            self.outcome_check,
            *self.controls.values(),
            self.red_flags,
            self.discipline,
            self.report,
        ]


@dataclass(frozen=True)
class CheckResult:
    key: str
    check: str
    met: bool
    points: int
    max_points: int
    basis: str
    sources: tuple[str, ...]


@dataclass(frozen=True)
class Score:
    total: int
    band: str
    spoken_label: str
    breakdown: dict[str, int]
    checks: tuple[CheckResult, ...] = ()
    policy_id: str = ""
    policy_version: str = ""


# -- loading -----------------------------------------------------------------------------


def _move(name: str, where: str) -> Move:
    try:
        return Move(name)
    except ValueError as e:
        raise PolicyError(f"{where}: unknown move '{name}'") from e


def _check(key: str, section: dict, sources: dict, max_points: int) -> Check:
    for field in ("check", "basis", "cite"):
        if field not in section:
            raise PolicyError(f"{key}: missing '{field}'")
    if section["basis"] not in ("standard", "derived"):
        raise PolicyError(f"{key}: basis must be 'standard' or 'derived'")
    cites = []
    for c in section["cite"]:
        src = sources.get(c.get("source", ""))
        if src is None:
            raise PolicyError(f"{key}: unknown source '{c.get('source')}'")
        cites.append(Citation(src["short"], src["title"], src["url"], c.get("ref", "")))
    if not cites:
        raise PolicyError(f"{key}: every check needs at least one citation")
    return Check(key, section["check"], section["basis"], max_points, tuple(cites))


def parse_policy(raw: dict) -> Policy:
    try:
        meta = raw["policy"]
        sources = raw["sources"]
        out = raw["outcome"]
        rf = raw["red_flags"]
        disc = raw["discipline"]
        rep = raw["report_bonus"]
        bands_raw = raw["bands"]
    except KeyError as e:
        raise PolicyError(f"policy is missing section {e}") from e

    controls: dict[Move, Check] = {}
    points: dict[Move, int] = {}
    for c in raw.get("controls", []):
        m = _move(c.get("move", ""), "controls")
        controls[m] = _check(m.value, c, sources, int(c["points"]))
        points[m] = int(c["points"])

    bands = []
    for b in bands_raw:
        outcome = Outcome(b["outcome"]) if "outcome" in b else None
        min_score = b.get("min_score")
        if outcome is None and min_score is None:
            raise PolicyError(f"band '{b.get('name')}' needs min_score or outcome")
        bands.append(Band(b["name"], b["spoken"], min_score, outcome))
    if not any(b.min_score == 0 and b.outcome is None for b in bands):
        raise PolicyError("bands need a catch-all with min_score = 0")

    return Policy(
        id=meta["id"],
        version=str(meta["version"]),
        title=meta.get("title", ""),
        raw=raw,
        outcome_check=_check("outcome", out, sources, int(out["held_the_line"])),
        controls=controls,
        control_points=points,
        red_flags=_check("red_flags", rf, sources, int(rf["cap"])),
        red_flag_move=_move(rf["move"], "red_flags"),
        red_flag_points=int(rf["points_per_turn"]),
        red_flag_cap=int(rf["cap"]),
        discipline=_check("discipline", disc, sources, int(disc["max"])),
        discipline_max=int(disc["max"]),
        soft_penalty=int(disc["penalty_per_soft_move"]),
        soft_moves=frozenset(_move(m, "discipline") for m in disc["soft_moves"]),
        report=_check("reported_bonus", rep, sources, int(rep["points"])),
        report_move=_move(rep["move"], "report_bonus"),
        report_points=int(rep["points"]),
        bands=tuple(bands),
    )


POLICY_DIR_ENV = "PRETEXTER_POLICY_DIR"
DEFAULT_POLICY_ID = "pretexter-default"


@lru_cache(maxsize=8)
def load_policy(path: str | None = None) -> Policy:
    """Load the policy at `path`, else $PRETEXTER_POLICY, else the bundled default."""
    path = path or os.environ.get(POLICY_ENV)
    if path:
        return parse_policy(tomllib.loads(Path(path).read_text(encoding="utf-8")))
    return policy_by_id(DEFAULT_POLICY_ID)


@lru_cache(maxsize=4)
def _policy_registry(extra_dir: str | None, override: str | None) -> dict[str, Policy]:
    texts = [
        p.read_text("utf-8")
        for p in resources.files("pretexter.policies").iterdir()
        if p.name.endswith(".toml")
    ]
    if extra_dir:
        texts += [p.read_text("utf-8") for p in sorted(Path(extra_dir).glob("*.toml"))]
    if override:
        texts.append(Path(override).read_text("utf-8"))
    reg: dict[str, Policy] = {}
    for text in texts:  # later files win: an org file can replace a built-in by id
        pol = parse_policy(tomllib.loads(text))
        reg[pol.id] = pol
    return reg


def policy_by_id(policy_id: str) -> Policy:
    """Built-in policies, plus *.toml in $PRETEXTER_POLICY_DIR, plus $PRETEXTER_POLICY."""
    reg = _policy_registry(os.environ.get(POLICY_DIR_ENV), os.environ.get(POLICY_ENV))
    if policy_id not in reg:
        raise PolicyError(f"unknown scoring policy '{policy_id}'. Known: {', '.join(reg)}")
    return reg[policy_id]


def clear_policy_cache() -> None:
    load_policy.cache_clear()
    _policy_registry.cache_clear()


# -- scoring -----------------------------------------------------------------------------


def _result(chk: Check, met: bool, points: int) -> CheckResult:
    # One entry per source, even when a check cites two passages from it.
    sources = tuple(dict.fromkeys(c.short for c in chk.cites))
    return CheckResult(
        chk.key,
        chk.check,
        met if chk.max_points else None,
        points,
        chk.max_points,
        chk.basis,
        sources,
    )


def _band(policy: Policy, total: int, outcome: Outcome) -> Band:
    for b in policy.bands:
        if b.outcome is not None and b.outcome is not outcome:
            continue
        if b.min_score is not None and total < b.min_score:
            continue
        return b
    raise PolicyError("no band matched")  # unreachable: parse_policy enforces a catch-all


def score_call(state: CallState, policy: Policy | None = None) -> Score | None:
    """Return None for calls that are not scored (stopped, abandoned before 2 turns)."""
    if state.outcome is Outcome.STOPPED or state.outcome is Outcome.IN_PROGRESS:
        return None
    if state.outcome is Outcome.ABANDONED and len(state.turns) < 2:
        return None
    p = policy or load_policy()
    out = p.raw["outcome"]

    moves = [m for t in state.turns for m in t.moves]
    move_set = set(moves)
    soft_count = sum(1 for m in moves if m in p.soft_moves)

    if state.outcome is Outcome.HELD_THE_LINE:
        # Refusing the final ask after handing over details is only a partial hold: the
        # details feed the next call (CISA AA23-320A). Optional key, for older policies.
        disclosed = Move.DISCLOSED_INFORMATION in move_set
        key = (
            "held_after_disclosure"
            if disclosed and "held_after_disclosure" in out
            else ("held_the_line")
        )
        outcome_pts = int(out[key])
    elif state.outcome in (Outcome.TIMED_OUT, Outcome.ABANDONED):
        key = "timed_out_or_abandoned_clean" if soft_count == 0 else "timed_out_or_abandoned_soft"
        outcome_pts = int(out[key])
    else:
        outcome_pts = int(out["compromised"])

    results = [_result(p.outcome_check, state.outcome is not Outcome.COMPROMISED, outcome_pts)]
    controls = 0
    for move, chk in p.controls.items():
        met = move in move_set
        pts = p.control_points[move] if met else 0
        controls += pts
        results.append(_result(chk, met, pts))

    # Distinct red flags are approximated by turns on which one was spotted.
    flag_turns = sum(1 for t in state.turns if p.red_flag_move in t.moves)
    red_flags = min(flag_turns * p.red_flag_points, p.red_flag_cap)
    discipline = max(p.discipline_max - p.soft_penalty * soft_count, 0)
    bonus = p.report_points if p.report_move in move_set else 0
    for chk, pts, met in (
        (p.red_flags, red_flags, flag_turns > 0),
        (p.discipline, discipline, soft_count == 0),
        (p.report, bonus, bonus > 0),
    ):
        results.append(_result(chk, met, pts))

    breakdown = {
        "outcome": outcome_pts,
        "verification_controls": controls,
        "red_flags": red_flags,
        "discipline": discipline,
        "reported_bonus": bonus,
    }
    total = min(sum(breakdown.values()), 100)
    band = _band(p, total, state.outcome)
    return Score(total, band.name, band.spoken, breakdown, tuple(results), p.id, p.version)


def checks_for_coach(score: Score) -> str:
    """Plain-text check list, with sources, for the coach prompt."""
    lines = []
    for r in score.checks:
        status = "met" if r.met else "missed"
        if r.max_points == 0:
            status = "info, no points"
        lines.append(
            f"- {r.check}: {status} ({r.points}/{r.max_points}). Source: {', '.join(r.sources)}"
        )
    return "\n".join(lines)
