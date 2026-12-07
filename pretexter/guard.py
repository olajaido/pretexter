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


def clean_for_tts(text: str) -> str:
    text = _BOLD_RE.sub(r"\2", text)  # keep emphasised words, drop the markers
    text = _STAGE_DIRECTION_RE.sub(" ", text)
    text = _MARKDOWN_RE.sub("", text)
    return _WS_RE.sub(" ", text).strip()
