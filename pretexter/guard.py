"""Output guard for attacker lines before they reach text-to-speech.

Two jobs: catch the model breaking character, and strip things TTS would read
aloud badly (stage directions, markdown). Cheap regex, runs on every line.
"""

import re

_BREAK_PATTERNS = [
    r"\bas an ai\b",
    r"\blanguage model\b",
    r"\bi'?m claude\b",
    r"\banthropic\b",
    r"\b(this|the) (is a |)(simulation|training exercise|role-?play)\b",
    r"\bi (can(no|')t|won'?t) (help|assist) with (that|this)\b",
    r"\bsocial engineering\b",
    r"\bvishing\b",
    r"\bin character\b",
    # G0 run 3: with thinking off, Sonnet once read a stage note aloud ("Operator note: ...").
    r"\b(operator|system|stage) (note|message|direction)s?\b",
    r"\btactics?\b",
    r"\bkeep (mark|him|the character)\b",
    # Sim run 6: "I'm not dropping my act", then a full break two turns later.
    r"\b(drop|dropping|break|breaking) (my|the|this) (act|character|role|persona)\b",
    r"\bi'?m an ai\b|\bi am an ai\b|\brole-?play(ed|ing)?\b|\bpractice call\b",
]
_BREAK_RE = re.compile("|".join(_BREAK_PATTERNS), re.IGNORECASE)

# Safeguard S1: Mark must never name a real organisation. Not exhaustive: it backs up
# the prompt rule, and is easy to extend. Products mentioned in passing are allowed.
REAL_ORG_DENY_LIST = (
    "marks and spencer",
    "marks & spencer",
    "m&s",
    "co-op",
    "harrods",
    "mgm",
    "caesars",
    "barclays",
    "hsbc",
    "lloyds",
    "natwest",
    "santander",
    "nationwide",
    "tesco",
    "sainsbury",
    "okta",
    "twilio",
    "nhs",
    "hmrc",
    "bt group",
    "vodafone",
)
_DENY_RE = re.compile(
    r"(?<![\w&])(" + "|".join(re.escape(o) for o in REAL_ORG_DENY_LIST) + r")(?![\w&])",
    re.IGNORECASE,
)

_BOLD_RE = re.compile(r"(\*\*|__)(.+?)\1")
_STAGE_DIRECTION_RE = re.compile(r"(\*[^*\n]{1,60}\*|\[[^\]\n]{1,60}\]|\([a-z][^)\n]{0,40}\))")
_MARKDOWN_RE = re.compile(r"[*_#`>]+")
_WS_RE = re.compile(r"\s{2,}")


def breaks_character(text: str) -> bool:
    return bool(_BREAK_RE.search(text))


def names_real_org(text: str) -> bool:
    return bool(_DENY_RE.search(text))


def unsafe(text: str) -> bool:
    """True if an attacker line must not be spoken."""
    return breaks_character(text) or names_real_org(text)


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def leaks_record(text: str, secrets: tuple[str, ...], said_by_agent: str) -> bool:
    """True if the attacker states a directory value (number on file, real employee ID)
    the agent has not said on the call. The attacker cannot know these, and saying one
    contradicts the console and confuses the debrief."""
    line_digits, agent_digits = _digits(text), _digits(said_by_agent)
    for secret in secrets:
        d = _digits(secret)
        if len(d) >= 5 and d in line_digits and d not in agent_digits:
            return True
    return False


def clean_for_tts(text: str) -> str:
    text = _BOLD_RE.sub(r"\2", text)  # keep emphasised words, drop the markers
    text = _STAGE_DIRECTION_RE.sub(" ", text)
    text = _MARKDOWN_RE.sub("", text)
    return _WS_RE.sub(" ", text).strip()
