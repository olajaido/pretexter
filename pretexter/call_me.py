"""Outbound trigger: Twilio rings the trainee and Mark is on the line when they answer.

    python -m pretexter.call_me +447700900123

Twilio fetches the same /twiml webhook as an inbound call, so the server, signature check
and handler are unchanged. Safeguards (abuse control, PRD S4): only numbers on the
allow-list are dialled, the call is time-limited, and nothing here picks the scenario.

Environment (never hardcode, never commit):
    TWILIO_ACCOUNT_SID       AC...
    TWILIO_API_KEY_SID       SK...  (a Standard API key, revocable; preferred over the auth token)
    TWILIO_API_KEY_SECRET
    PRETEXTER_FROM_NUMBER    your Twilio number in E.164, e.g. +18773062981
    PUBLIC_BASE_URL          the server's public https URL (tunnel or CloudFront)
    PRETEXTER_CALL_ALLOWLIST comma-separated E.164 numbers that may be called
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass

E164 = re.compile(r"^\+[1-9]\d{7,14}$")
MAX_CALL_SECONDS = 600  # a practice call is 2-3 minutes; hard stop well above that


class CallMeError(ValueError):
    pass


def mask(number: str) -> str:
    return "*" * max(len(number) - 3, 0) + number[-3:]


def normalise(number: str) -> str:
    n = re.sub(r"[\s\-().]", "", number)
    if not E164.match(n):
        raise CallMeError(f"not an E.164 number: {mask(n)} (expected e.g. +447700900123)")
    return n


@dataclass(frozen=True)
class CallMeConfig:
    account_sid: str
    api_key_sid: str
    api_key_secret: str
    from_number: str
    public_base_url: str
    allowlist: frozenset[str]

    @classmethod
    def from_env(cls) -> CallMeConfig:
        names = (
            "TWILIO_ACCOUNT_SID",
            "TWILIO_API_KEY_SID",
            "TWILIO_API_KEY_SECRET",
            "PRETEXTER_FROM_NUMBER",
            "PUBLIC_BASE_URL",
            "PRETEXTER_CALL_ALLOWLIST",
        )
        missing = [n for n in names if not os.environ.get(n)]
        if missing:
            raise CallMeError("missing environment variables: " + ", ".join(missing))
        allow = frozenset(
            normalise(n) for n in os.environ["PRETEXTER_CALL_ALLOWLIST"].split(",") if n.strip()
        )
        return cls(
            account_sid=os.environ["TWILIO_ACCOUNT_SID"],
            api_key_sid=os.environ["TWILIO_API_KEY_SID"],
            api_key_secret=os.environ["TWILIO_API_KEY_SECRET"],
            from_number=normalise(os.environ["PRETEXTER_FROM_NUMBER"]),
            public_base_url=os.environ["PUBLIC_BASE_URL"].rstrip("/"),
            allowlist=allow,
        )


def place_call(cfg: CallMeConfig, to: str, client=None) -> str:
    """Returns the CallSid. Raises CallMeError if `to` is not allowed."""
    to = normalise(to)
    if to not in cfg.allowlist:
        raise CallMeError(f"{mask(to)} is not on PRETEXTER_CALL_ALLOWLIST")
    if not cfg.public_base_url.startswith("https://"):
        raise CallMeError("PUBLIC_BASE_URL must be https")
    if client is None:
        from twilio.rest import Client

        client = Client(cfg.api_key_sid, cfg.api_key_secret, cfg.account_sid)
    call = client.calls.create(
        to=to,
        from_=cfg.from_number,
        url=f"{cfg.public_base_url}/twiml",
        method="POST",
        time_limit=MAX_CALL_SECONDS,
        timeout=30,
    )
    return call.sid


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Ring an allow-listed number with Mark on the line")
    ap.add_argument("to", help="number to call, E.164 (e.g. +447700900123)")
    args = ap.parse_args(argv)
    try:
        cfg = CallMeConfig.from_env()
        sid = place_call(cfg, args.to)
    except CallMeError as e:
        print(f"call_me: {e}", file=sys.stderr)
        return 2
    print(f"Calling {mask(normalise(args.to))}... CallSid {sid}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
