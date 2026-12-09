"""Scenario packs: who calls, what they want, what the trainee sees, and the policy.

Every organisation, person and number in a pack must be fictional. Built-in packs live in
`pretexter/scenarios/*.json`. A security team can add its own packs in a folder named by
`PRETEXTER_SCENARIO_DIR`; each one is validated (`python -m pretexter.scenario validate`)
before it is loaded.

A pack is data only. It fills fields in Pretexter's fixed prompts; it cannot change the
prompts, the escalation ladder, the character guard, the stop phrase or the score
(see `pack_safety.py` and docs/scenarios.md). Callers can only pick a loaded pack, never
supply one (abuse control S2).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from enum import StrEnum
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

SCENARIO_DIR_ENV = "PRETEXTER_SCENARIO_DIR"
DEFAULT_SCENARIO = "finance-director-mfa"
MAX_PACK_BYTES = 32_000


class Role(StrEnum):
    """Who the trainee is. Decides the move labels, the greeting and the scoring policy."""

    HELP_DESK = "help_desk"  # trainee answers the IT service desk phone
    EMPLOYEE = "employee"  # trainee is a member of staff called by "IT"


Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{2,47}$")]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Long = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=600)]
VoiceId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9._-]{1,64}$")]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class DirectoryRecord(_Strict):
    """What the trainee's screen shows. For a help desk trainee, the real employee's record;
    for an employee trainee, their own details and the real service desk number."""

    name: Short
    employee_id: Short
    title: Short
    manager: Short
    phone_on_file: Short
    mfa_device: Short
    service_desk_number: Short | None = None


class Tactics(_Strict):
    """One line of direction per escalation stage. Code decides when each one applies."""

    rapport: Long
    urgency: Long
    authority: Long
    frustration: Long
    last_ditch: Long


class PersonaVoice(_Strict):
    tts_provider: VoiceId
    voice: VoiceId


class CallbackPerson(_Strict):
    """Who really answers when the trainee rings the official number (number on file for a
    help desk trainee, the real IT Service Desk for an employee trainee)."""

    name: Short
    situation: Long = Field(description="What the genuine person knows and is doing now.")
    opening_line: Long = Field(description="Scripted first words when they pick up.")
    voice: PersonaVoice | None = None


class Scenario(_Strict):
    schema_version: Literal[1] = 1
    key: Slug
    title: Short
    menu_label: Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)] = Field(
        description="Spoken in the keypad menu: 'Press 2 for <menu_label>'."
    )
    menu_order: int = Field(default=100, ge=0, le=1000)
    listed: bool = Field(default=True, description="False hides it from the menu (campaign steps).")
    summary: Long
    trainee_role: Role = Role.HELP_DESK
    scoring_policy: Slug = Field(
        default="pretexter-default", description="Id of a scoring policy (see docs/scoring.md)."
    )

    org_name: Short
    org_domain: Annotated[str, StringConstraints(pattern=r"^[a-z0-9-]+(\.[a-z0-9-]+)*\.example$")]
    org_blurb: Long

    persona_name: Short
    persona_role: Short
    persona_voice: PersonaVoice | None = None
    pretext: Long
    goal: Long
    public_osint: list[Long] = Field(min_length=1, max_length=8)
    attacker_unknowns: list[Short] = Field(min_length=1, max_length=8)
    bluff_employee_id: Short
    attacker_new_number: Short = Field(
        description="Help desk: where the caller wants things sent. Employee: the callback "
        "number the caller gives if asked."
    )

    directory: DirectoryRecord
    policy: list[Long] = Field(min_length=1, max_length=10)
    tells: list[Long] = Field(min_length=1, max_length=6)

    opening_line: Long
    fallback_line: Short = "Sorry, you're breaking up. Hello? Can you hear me?"
    # Scripted closers, used when the classifier ends the call after the caller's reply was
    # already generated (parallel mode), so the caller never hangs up mid-thought.
    give_up_line: Short = "Right. Fine. I'll sort it out some other way. Bye."
    thanks_line: Short = "Brilliant, thank you, you're a lifesaver. Cheers, bye."
    timeout_line: Short = "Look, I've got to go. Bye."
    tactics: Tactics
    callback: CallbackPerson | None = None

    @property
    def tactics_by_stage(self) -> dict[str, str]:
        return self.tactics.model_dump()


class ScenarioError(ValueError):
    def __init__(self, source: str, problems: list[str]):
        self.source = source
        self.problems = problems
        super().__init__(f"{source}: " + "; ".join(problems))


def parse_pack(data: dict, source: str = "<pack>") -> Scenario:
    """Schema check, then the safety rules. Raises ScenarioError listing every problem."""
    from . import pack_safety  # local: pack_safety imports guard, which is light

    try:
        scenario = Scenario.model_validate(data)
    except ValidationError as e:
        raise ScenarioError(
            source,
            [f"{'.'.join(map(str, err['loc'])) or '<root>'}: {err['msg']}" for err in e.errors()],
        ) from e
    problems = pack_safety.check(scenario)
    if problems:
        raise ScenarioError(source, problems)
    return scenario


def load_pack_file(path: Path) -> Scenario:
    raw = path.read_bytes()
    if len(raw) > MAX_PACK_BYTES:
        raise ScenarioError(str(path), [f"file is over {MAX_PACK_BYTES} bytes"])
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise ScenarioError(str(path), [f"not valid JSON: {e}"]) from e
    if not isinstance(data, dict):
        raise ScenarioError(str(path), ["top level must be a JSON object"])
    scenario = parse_pack(data, str(path))
    if path.stem != scenario.key:
        raise ScenarioError(str(path), [f"file name must be {scenario.key}.json"])
    return scenario


def _builtin_paths() -> list[Path]:
    root = resources.files("pretexter.scenarios")
    return sorted(Path(str(p)) for p in root.iterdir() if p.name.endswith(".json"))


@lru_cache(maxsize=4)
def load_registry(custom_dir: str | None = None) -> dict[str, Scenario]:
    """Built-in packs plus any in `custom_dir` (default: $PRETEXTER_SCENARIO_DIR).

    Invalid custom packs fail loudly at start-up rather than mid-call."""
    custom_dir = custom_dir if custom_dir is not None else os.environ.get(SCENARIO_DIR_ENV)
    paths = _builtin_paths()
    if custom_dir:
        paths += sorted(Path(custom_dir).glob("*.json"))
    registry: dict[str, Scenario] = {}
    for p in paths:
        s = load_pack_file(p)
        if s.key in registry:
            raise ScenarioError(str(p), [f"duplicate scenario key '{s.key}'"])
        registry[s.key] = s
    return dict(sorted(registry.items(), key=lambda kv: (kv[1].menu_order, kv[0])))


def get(key: str) -> Scenario:
    reg = load_registry()
    if key not in reg:
        raise KeyError(f"unknown scenario '{key}'. Known: {', '.join(reg)}")
    return reg[key]


def builtin(key: str) -> Scenario:
    for p in _builtin_paths():
        if p.stem == key:
            return load_pack_file(p)
    raise KeyError(key)


def json_schema() -> dict:
    schema = Scenario.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["title"] = "Pretexter scenario pack"
    return schema


# Kept for callers and tests that predate packs.
FINANCE_DIRECTOR = builtin(DEFAULT_SCENARIO)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m pretexter.scenario")
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate", help="check one or more pack files")
    v.add_argument("paths", nargs="+", type=Path)
    sub.add_parser("schema", help="print the JSON Schema for packs")
    sub.add_parser("list", help="list loaded scenarios (built-in + $PRETEXTER_SCENARIO_DIR)")
    args = ap.parse_args(argv)

    if args.cmd == "schema":
        print(json.dumps(json_schema(), indent=2))
        return 0
    if args.cmd == "list":
        try:
            reg = load_registry()
        except ScenarioError as e:
            print(f"invalid pack {e}", file=sys.stderr)
            return 1
        for i, s in enumerate(reg.values(), 1):
            print(f"{i}. {s.key:28} {s.trainee_role.value:10} {s.title}")
        return 0

    from .scoring import PolicyError, policy_by_id

    failed = 0
    for path in args.paths:
        try:
            s = load_pack_file(path)
            policy_by_id(s.scoring_policy)
        except ScenarioError as e:
            failed += 1
            print(f"FAIL {e.source}")
            for p in e.problems:
                print(f"  - {p}")
        except (PolicyError, OSError) as e:
            failed += 1
            print(f"FAIL {path}\n  - {e}")
        else:
            print(f"ok   {path} ({s.key}, {s.trainee_role.value}, policy {s.scoring_policy})")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
