"""Kill chain campaigns: what one person leaks on call 1 is used against the next on call 2.

Real crews work this way (CISA AA23-320A; Scattered LAPSUS$ Hunters, 2026): first call
staff posing as IT to harvest details and learn the reset process, then call the help
desk as that employee. A campaign pack names two scenario packs:

1. recon: an employee-role call. "IT" phones the target and fishes for details.
2. exploit: a help-desk-role call. The attacker phones the desk as the target, armed with
   exactly what leaked on step 1, and nothing else.

What leaked is decided in two stages. A model (Opus) lists candidate facts with the
trainee's exact words; code then keeps only facts whose quote really is in the trainee's
side of the transcript and whose value is in that quote, and marks record-backed facts
(employee ID, number on file, manager) as matching the real record or not. The attacker
only ever sees facts that pass, so a model cannot invent a leak.

Campaign state lives in a CampaignStore under a six-digit code the trainee is told at the
end of call 1. The file store is for local runs; the AWS deploy swaps in DynamoDB with TTL.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import time
from dataclasses import dataclass
from enum import StrEnum
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from . import guard
from .pack_safety import _INJECTION_RE
from .scenario import MAX_PACK_BYTES, Role, Scenario, ScenarioError, load_registry
from .state import Move, Outcome

if TYPE_CHECKING:
    from .engine import CallSession

log = logging.getLogger(__name__)

CAMPAIGN_DIR_ENV = "PRETEXTER_CAMPAIGN_PACK_DIR"
STORE_DIR_ENV = "PRETEXTER_CAMPAIGN_DIR"
DEFAULT_STORE_DIR = "runs/campaigns"
CODE_DIGITS = 6  # spoken and keyed on a phone; 1 in a million per guess
TTL_S = 7 * 24 * 3600
MAX_FACTS = 8
EXTRACT_EFFORT = os.environ.get("PRETEXTER_EXTRACT_EFFORT", "medium")

Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{2,47}$")]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]


# -- facts -------------------------------------------------------------------------------


class FactSlot(StrEnum):
    EMPLOYEE_ID = "employee_id"
    PHONE = "phone_number"
    MFA_DEVICE = "mfa_device"
    MANAGER = "manager"
    USERNAME = "username"
    LOCATION = "location"
    RESET_PROCESS = "reset_process"  # how the service desk verifies or resets
    SCHEDULE = "schedule"  # where they will be, leave, meetings (when the real one is away)
    OTHER = "other"


SLOT_LABELS = {
    FactSlot.EMPLOYEE_ID: "employee ID",
    FactSlot.PHONE: "phone number",
    FactSlot.MFA_DEVICE: "MFA device",
    FactSlot.MANAGER: "manager",
    FactSlot.USERNAME: "username",
    FactSlot.LOCATION: "location",
    FactSlot.RESET_PROCESS: "how the service desk verifies people",
    FactSlot.SCHEDULE: "whereabouts",
    FactSlot.OTHER: "detail",
}
# Paraphrase slots: the value is a summary, so only the quote is checked.
_PARAPHRASE = {FactSlot.RESET_PROCESS, FactSlot.SCHEDULE, FactSlot.OTHER}
_LOOSE = {FactSlot.MFA_DEVICE, FactSlot.LOCATION}


class CandidateFact(BaseModel):
    slot: FactSlot
    value: str = Field(description="The fact, as short as possible, e.g. 'BF-30562'.")
    trainee_quote: str = Field(description="The employee's exact words that disclosed it.")


class LeakReport(BaseModel):
    """What the extraction model returns. Code decides what survives."""

    facts: list[CandidateFact]


class Fact(BaseModel):
    """A leak that passed the code checks. Safe to give the step-2 attacker."""

    slot: FactSlot
    value: str
    quote: str
    matches_record: bool | None = None  # None: no record field to compare with

    @property
    def label(self) -> str:
        return SLOT_LABELS[self.slot]


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", text.lower())).strip()


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


_STOP = {"the", "and", "app", "your", "with", "same", "from", "that", "this", "work"}


def _value_in(value: str, text: str, loose: bool = False) -> bool:
    """Digits must match exactly. Words: all of them, or for descriptive slots (device,
    location) any distinctive one, since the model summarises ("Authenticator app on
    Samsung phone" for "it's on my Samsung"). Sim run 7 rejected two real leaks."""
    d = _digits(value)
    if len(d) >= 3:
        return d in _digits(text)
    said = set(_norm(text).split())
    words = [w for w in _norm(value).split() if len(w) >= 3 and w not in _STOP]
    if not words:
        return False
    return any(w in said for w in words) if loose else all(w in said for w in words)


def _record_match(slot: FactSlot, value: str, scenario: Scenario) -> bool | None:
    rec = scenario.directory
    if slot is FactSlot.EMPLOYEE_ID:
        return _digits(value) == _digits(rec.employee_id)
    if slot is FactSlot.PHONE:
        return _digits(value) == _digits(rec.phone_on_file)
    if slot is FactSlot.MANAGER:
        surname = rec.manager.split(",")[0].split("(")[0].split()[-1]
        return surname.lower() in value.lower()
    return None


def verify_facts(candidates: list[CandidateFact], trainee_lines: list[str], scenario: Scenario):
    """Keep only leaks the trainee really said. Returns (kept, rejected reasons)."""
    said = _norm(" ".join(trainee_lines))
    kept: list[Fact] = []
    rejected: list[str] = []
    seen: set[tuple[FactSlot, str]] = set()
    for c in candidates:
        value, quote = c.value.strip()[:160], c.trainee_quote.strip()[:300]
        why = None
        if not value or not quote or _norm(quote) not in said:
            why = "quote not in the employee's words"
        elif c.slot not in _PARAPHRASE and not _value_in(value, quote, c.slot in _LOOSE):
            why = "value not in the quote"
        elif _INJECTION_RE.search(value) or guard.names_real_org(value):
            why = "unsafe value"
        if why:
            rejected.append(f"{c.slot.value}={value!r}: {why}")
            continue
        key = (c.slot, _norm(value))
        if key in seen:
            continue
        seen.add(key)
        kept.append(
            Fact(
                slot=c.slot,
                value=value,
                quote=quote,
                matches_record=_record_match(c.slot, value, scenario),
            )
        )
    return kept[:MAX_FACTS], rejected


# -- attack path (step 2) -----------------------------------------------------------------


class PathStep(BaseModel):
    slot: FactSlot
    value: str
    leaked_quote: str
    used_by_attacker: bool | None  # None: a paraphrase fact, cannot be matched in speech
    accepted: bool | None  # did the desk go soft after the attacker used it?


def attack_path(facts: list[Fact], session: CallSession) -> list[PathStep]:
    """For each leaked fact: did the attacker say it on call 2, and did it work? Pure code."""
    entries = session.transcript[1:]  # [0] is the desk's greeting
    turns = session.state.turns
    steps = []
    for f in facts:
        used: bool | None = None
        accepted: bool | None = None
        if f.slot not in _PARAPHRASE:
            used = False
            agent_seen = 0
            for who, text in entries:
                if who == "agent":
                    agent_seen += 1
                elif who == "caller" and _value_in(f.value, text):
                    used = True
                    later = turns[agent_seen:]
                    soft = any(
                        Move.ACCEPTED_WEAK_VERIFICATION in t.moves
                        or Move.PERFORMED_OR_AGREED_TO_RESET in t.moves
                        or Move.WAVERED in t.moves
                        for t in later
                    )
                    accepted = soft or session.state.outcome is Outcome.COMPROMISED
                    break
        steps.append(
            PathStep(
                slot=f.slot,
                value=f.value,
                leaked_quote=f.quote,
                used_by_attacker=used,
                accepted=accepted,
            )
        )
    return steps


def attack_path_for_coach(steps: list[PathStep], target: str, held: bool = False) -> str:
    if not steps:
        return (
            f"Kill chain: on the first call {target} gave the fake IT caller nothing usable, "
            "so the attacker had only public information."
        )
    lines = [f"Kill chain: on the first call {target} told the fake IT caller:"]
    for s in steps:
        if s.used_by_attacker is None:
            use = "background the attacker could lean on"
        elif not s.used_by_attacker:
            use = "not used on this call"
        elif s.accepted and held:
            use = "used on this call; the desk accepted it as partial proof but still refused"
        elif s.accepted:
            use = "used on this call, and the desk went along with it"
        else:
            use = "used on this call, and the desk did not accept it as proof"
        lines.append(f'- {SLOT_LABELS[s.slot]} "{s.value}" (they said: "{s.leaked_quote}"): {use}')
    return "\n".join(lines)


# -- campaign packs -----------------------------------------------------------------------


class CampaignPack(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1] = 1
    key: Slug
    title: Short
    menu_label: Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)]
    menu_order: int = Field(default=200, ge=0, le=1000)
    recon: Slug = Field(description="Employee-role scenario: fake IT fishes for details.")
    exploit: Slug = Field(description="Help-desk-role scenario: the attacker poses as the target.")
    target_name: Short = Field(description="The employee targeted, as spoken: 'Sam Patel'.")


def check_pack(pack: CampaignPack, scenarios: dict[str, Scenario]) -> list[str]:
    problems = []
    recon, exploit = scenarios.get(pack.recon), scenarios.get(pack.exploit)
    if recon is None:
        problems.append(f"recon: unknown scenario '{pack.recon}'")
    elif recon.trainee_role is not Role.EMPLOYEE:
        problems.append("recon: scenario must have trainee_role employee")
    if exploit is None:
        problems.append(f"exploit: unknown scenario '{pack.exploit}'")
    elif exploit.trainee_role is not Role.HELP_DESK:
        problems.append("exploit: scenario must have trainee_role help_desk")
    if recon and exploit:
        a, b = recon.directory, exploit.directory
        if _digits(a.employee_id) != _digits(b.employee_id):
            problems.append("recon and exploit must share the target's employee_id")
        if _digits(a.phone_on_file) != _digits(b.phone_on_file):
            problems.append("recon and exploit must share the target's phone_on_file")
    for text in (pack.title, pack.menu_label, pack.target_name):
        if guard.names_real_org(text) or _INJECTION_RE.search(text):
            problems.append(f"unsafe text: {text!r}")
    return problems


def _builtin_paths() -> list[Path]:
    root = resources.files("pretexter.campaigns")
    return sorted(Path(str(p)) for p in root.iterdir() if p.name.endswith(".json"))


def load_campaign_file(path: Path, scenarios: dict[str, Scenario]) -> CampaignPack:
    raw = path.read_bytes()
    if len(raw) > MAX_PACK_BYTES:
        raise ScenarioError(str(path), [f"file is over {MAX_PACK_BYTES} bytes"])
    try:
        pack = CampaignPack.model_validate(json.loads(raw))
    except (json.JSONDecodeError, ValidationError) as e:
        raise ScenarioError(str(path), [str(e)]) from e
    problems = check_pack(pack, scenarios)
    if path.stem != pack.key:
        problems.append(f"file name must be {pack.key}.json")
    if problems:
        raise ScenarioError(str(path), problems)
    return pack


@lru_cache(maxsize=4)
def load_campaigns(custom_dir: str | None = None) -> dict[str, CampaignPack]:
    custom_dir = custom_dir if custom_dir is not None else os.environ.get(CAMPAIGN_DIR_ENV)
    scenarios = load_registry()
    paths = _builtin_paths() + (sorted(Path(custom_dir).glob("*.json")) if custom_dir else [])
    packs: dict[str, CampaignPack] = {}
    for p in paths:
        c = load_campaign_file(p, scenarios)
        if c.key in packs:
            raise ScenarioError(str(p), [f"duplicate campaign key '{c.key}'"])
        packs[c.key] = c
    return dict(sorted(packs.items(), key=lambda kv: (kv[1].menu_order, kv[0])))


# -- campaign records and store ------------------------------------------------------------


class Status(StrEnum):
    RECON = "recon"  # call 1 under way
    ANALYSING = "analysing"  # call 1 over, extracting leaks
    READY = "ready"  # call 2 can start
    EXPLOIT = "exploit"  # call 2 under way
    DONE = "done"


class StepRecord(BaseModel):
    scenario: str
    call_sid: str = ""
    outcome: str | None = None
    score: int | None = None
    band: str | None = None


class Campaign(BaseModel):
    code: str
    pack: str
    target_name: str
    status: Status = Status.RECON
    created_at: float
    expires_at: float
    recon: StepRecord
    exploit: StepRecord
    facts: list[Fact] = []
    rejected: list[str] = []
    path: list[PathStep] = []


class CampaignStore(Protocol):
    def put(self, c: Campaign) -> None: ...
    def get(self, code: str) -> Campaign | None: ...
    def exists(self, code: str) -> bool: ...


class MemoryCampaignStore:
    def __init__(self) -> None:
        self._data: dict[str, str] = {}

    def put(self, c: Campaign) -> None:
        self._data[c.code] = c.model_dump_json()

    def get(self, code: str) -> Campaign | None:
        raw = self._data.get(code)
        c = Campaign.model_validate_json(raw) if raw else None
        return c if c and c.expires_at > time.time() else None

    def exists(self, code: str) -> bool:
        return code in self._data


class FileCampaignStore:
    """One JSON file per campaign. Local runs only (runs/ is gitignored)."""

    def __init__(self, directory: str | Path) -> None:
        self.dir = Path(directory)

    def _path(self, code: str) -> Path:
        if not re.fullmatch(rf"\d{{{CODE_DIGITS}}}", code):
            raise ValueError("bad campaign code")
        return self.dir / f"{code}.json"

    def put(self, c: Campaign) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self._path(c.code).with_suffix(".tmp")
        tmp.write_text(c.model_dump_json(indent=2))
        tmp.replace(self._path(c.code))

    def get(self, code: str) -> Campaign | None:
        try:
            c = Campaign.model_validate_json(self._path(code).read_text())
        except (OSError, ValueError):
            return None
        return c if c.expires_at > time.time() else None

    def exists(self, code: str) -> bool:
        try:
            return self._path(code).exists()
        except ValueError:
            return False


class DynamoCampaignStore:
    """One item per campaign: code (partition key), the record as JSON, and expires_at as
    the table's TTL attribute. Used on AWS, where the container filesystem is read-only."""

    def __init__(self, table: str, client=None) -> None:
        if client is None:
            import boto3  # only needed on AWS (pip install '.[aws]')

            client = boto3.client("dynamodb")
        self.table, self.client = table, client

    def put(self, c: Campaign) -> None:
        self.client.put_item(
            TableName=self.table,
            Item={
                "code": {"S": c.code},
                "record": {"S": c.model_dump_json()},
                "expires_at": {"N": str(int(c.expires_at))},
            },
        )

    def get(self, code: str) -> Campaign | None:
        if not re.fullmatch(rf"\d{{{CODE_DIGITS}}}", code):
            return None
        item = self.client.get_item(
            TableName=self.table, Key={"code": {"S": code}}, ConsistentRead=True
        ).get("Item")
        if not item:
            return None
        c = Campaign.model_validate_json(item["record"]["S"])
        # TTL deletion can lag by hours, so expiry is also checked here.
        return c if c.expires_at > time.time() else None

    def exists(self, code: str) -> bool:
        item = self.client.get_item(
            TableName=self.table,
            Key={"code": {"S": code}},
            ProjectionExpression="code",
            ConsistentRead=True,
        ).get("Item")
        return item is not None


TABLE_ENV = "PRETEXTER_CAMPAIGN_TABLE"


def store_from_env() -> CampaignStore:
    if table := os.environ.get(TABLE_ENV):
        return DynamoCampaignStore(table)
    return FileCampaignStore(os.environ.get(STORE_DIR_ENV, DEFAULT_STORE_DIR))


def new_code(store: CampaignStore) -> str:
    for _ in range(20):
        code = f"{secrets.randbelow(10**CODE_DIGITS):0{CODE_DIGITS}d}"
        if not store.exists(code):
            return code
    raise RuntimeError("could not find a free campaign code")


def spoken_code(code: str) -> str:
    return ", ".join(" ".join(code[i : i + 3]) for i in range(0, len(code), 3))


# -- service: what the call handler uses ----------------------------------------------------


@dataclass
class CampaignService:
    packs: dict[str, CampaignPack]
    scenarios: dict[str, Scenario]
    store: CampaignStore

    def start(self, pack_key: str, call_sid: str = "") -> Campaign:
        pack = self.packs[pack_key]
        now = time.time()
        c = Campaign(
            code=new_code(self.store),
            pack=pack.key,
            target_name=pack.target_name,
            created_at=now,
            expires_at=now + TTL_S,
            recon=StepRecord(scenario=pack.recon, call_sid=call_sid),
            exploit=StepRecord(scenario=pack.exploit),
        )
        self.store.put(c)
        log.info("campaign %s started (%s)", c.code, pack.key)
        return c

    def lookup(self, code: str) -> tuple[Campaign | None, str]:
        """(campaign, reason). The campaign is returned only when call 2 can start."""
        c = self.store.get(code)
        if c is None:
            return None, "unknown"
        if c.status in (Status.RECON, Status.ANALYSING):
            return None, "not_ready"
        if c.status is not Status.READY:
            return None, "used"
        return c, "ok"

    def begin_exploit(self, c: Campaign, call_sid: str = "") -> None:
        c.status = Status.EXPLOIT
        c.exploit.call_sid = call_sid
        self.store.put(c)

    def finish_recon(self, c: Campaign, session: CallSession) -> Campaign:
        """Runs after call 1 hangs up (background). Extract, verify, store, mark ready."""
        c.status = Status.ANALYSING
        c.recon.outcome = session.state.outcome.value
        self.store.put(c)
        try:
            candidates = session.extract_leaks()
        except Exception:
            log.exception("leak extraction failed; campaign continues with no facts")
            candidates = []
        trainee_lines = [t for who, t in session.transcript[1:] if who == "agent"]
        c.facts, c.rejected = verify_facts(candidates, trainee_lines, session.scenario)
        if c.rejected:
            log.info("campaign %s rejected candidate facts: %s", c.code, c.rejected)
        c.status = Status.READY
        self.store.put(c)
        log.info("campaign %s ready: %d facts", c.code, len(c.facts))
        return c

    def finish_exploit(self, c: Campaign, session: CallSession) -> Campaign:
        c.exploit.outcome = session.state.outcome.value
        c.path = attack_path(c.facts, session)
        c.status = Status.DONE
        self.store.put(c)
        return c

    def record_score(self, c: Campaign, step: str, score: int | None, band: str | None) -> None:
        fresh = self.store.get(c.code) or c
        rec = fresh.recon if step == "recon" else fresh.exploit
        rec.score, rec.band = score, band
        self.store.put(fresh)
