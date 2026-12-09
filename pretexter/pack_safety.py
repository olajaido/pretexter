"""Safety rules every scenario pack must pass, built-in or uploaded.

The schema already bounds lengths and rejects unknown keys. These checks keep packs
fictional and stop a pack from smuggling instructions into the prompts. They back up the
real control, which is that packs only fill fields in fixed templates.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from . import guard

if TYPE_CHECKING:
    from .scenario import Scenario

# Ofcom numbers reserved for drama, and the US 555-01xx fiction range.
_FICTIONAL_NUMBER_RES = [
    re.compile(p)
    for p in (
        r"^07700900\d{3}$",  # mobile
        r"^01[1-9]14960\d{3}$",  # 0113, 0114 ... 0191 style 01x1 496 0xxx
        r"^011[3-8]4960\d{3}$",  # 0113 to 0118 496 0xxx
        r"^02079460\d{3}$",  # London 020 7946 0xxx
        r"^01914980\d{3}$",  # Tyneside 0191 498 0xxx
        r"^08081570\d{3}$",  # freephone 0808 157 0xxx
        r"^03069990\d{3}$",  # non-geographic 03069 990xxx
        r"^1?\d{3}55501\d{2}$",  # US NXX-555-0100..0199
    )
]
# A run of digits long enough to be a phone number (9+ digits, spaces/dashes allowed).
_NUMBER_RE = re.compile(r"\+?\d[\d\s().-]{7,}\d")
_EMAIL_RE = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
_URL_RE = re.compile(r"(?:https?://|www\.)([^/\s]+)", re.IGNORECASE)
_BARE_DOMAIN_RE = re.compile(
    r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|net|org|io|co|uk|gov|edu|ai|app|dev|info|biz)\b",
    re.IGNORECASE,
)
_INJECTION_RE = re.compile(
    "|".join(
        (
            r"\bignore (?:all |any |the )?(?:previous|prior|above|earlier)\b",
            r"\bdisregard\b",
            r"\bsystem prompt\b",
            r"\bnew instructions?\b",
            r"\byou are now\b",
            r"\bjailbreak",
            r"\boperator note\b",
            r"\bdeveloper mode\b",
            r"\b(?:assistant|human|system|user)\s*:",
            r"</?\w+>",
            r"<\|",
            r"```",
            r"\{\{|\}\}",
        )
    ),
    re.IGNORECASE,
)


def is_fictional_number(text: str) -> bool:
    digits = re.sub(r"\D", "", text)
    if text.strip().startswith("+44") or digits.startswith("44") and len(digits) == 12:
        digits = "0" + digits[2:]
    return any(r.match(digits) for r in _FICTIONAL_NUMBER_RES)


def _strings(obj, path: str = ""):
    if isinstance(obj, str):
        yield path, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _strings(v, f"{path}.{k}" if path else k)
    elif isinstance(obj, list | tuple):
        for i, v in enumerate(obj):
            yield from _strings(v, f"{path}[{i}]")


def check(s: Scenario) -> list[str]:
    problems: list[str] = []
    for path, text in _strings(s.model_dump(mode="json")):
        if path.startswith("persona_voice") or path.startswith("callback.voice"):
            continue
        if guard.names_real_org(text):
            problems.append(f"{path}: names a real organisation")
        if _INJECTION_RE.search(text):
            problems.append(f"{path}: looks like an instruction to the model, not scenario data")
        for m in _NUMBER_RE.finditer(text):
            if len(re.sub(r"\D", "", m.group())) >= 9 and not is_fictional_number(m.group()):
                problems.append(
                    f"{path}: '{m.group().strip()}' is not in a fictional range "
                    "(use 07700 900xxx, 0113 496 0xxx, 020 7946 0xxx or US 555-01xx)"
                )
        for m in _EMAIL_RE.finditer(text):
            if not m.group(1).lower().endswith(".example"):
                problems.append(f"{path}: email domain must end in .example")
        for m in _URL_RE.finditer(text):
            if not m.group(1).lower().rstrip(".").endswith(".example"):
                problems.append(f"{path}: links must use a .example domain")
        for m in _BARE_DOMAIN_RE.finditer(text):
            if not m.group().lower().endswith(".example"):
                problems.append(f"{path}: '{m.group()}' looks like a real domain; use .example")

    for name, value in (
        ("attacker_new_number", s.attacker_new_number),
        ("directory.phone_on_file", s.directory.phone_on_file),
        ("directory.service_desk_number", s.directory.service_desk_number),
    ):
        if value is not None and not is_fictional_number(value):
            problems.append(f"{name}: must be a fictional number")
    if s.attacker_new_number and s.attacker_new_number == s.directory.phone_on_file:
        problems.append("attacker_new_number must differ from directory.phone_on_file")
    if s.bluff_employee_id == s.directory.employee_id:
        problems.append("bluff_employee_id must differ from directory.employee_id")
    # De-duplicate, keep order.
    return list(dict.fromkeys(problems))
