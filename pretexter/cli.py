"""Interactive text call. You play the trainee (help desk agent, or employee).

python -m pretexter.cli --difficulty 2 [--scenario contractor-vpn]
"""

import argparse
import json
import logging
import sys

try:
    import termios
except ImportError:  # Windows
    termios = None

import anthropic

from .engine import CallSession
from .llm import MissingCredentialsError
from .scenario import DEFAULT_SCENARIO, Role, get, load_registry


def _read_turn() -> str:
    """Discard anything typed while Mark was replying. In the G0 run, a line typed during
    the wait was consumed as the next turn, so Mark answered it twice."""
    if termios is not None and sys.stdin.isatty():
        termios.tcflush(sys.stdin, termios.TCIFLUSH)
    return input("YOU: ").strip()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--scenario", default=DEFAULT_SCENARIO, choices=list(load_registry()))
    ap.add_argument("--difficulty", type=int, default=2, choices=[1, 2, 3])
    ap.add_argument("--timings", action="store_true", help="print per-turn latency")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING)

    scenario = get(args.scenario)
    d = scenario.directory
    if scenario.trainee_role is Role.HELP_DESK:
        print(f"\n=== {scenario.org_name} IT Service Desk (fictional) ===")
        print(
            f"Incoming call. Console lookup: {d.name}, {d.employee_id}, {d.title}, "
            f"manager {d.manager}, phone on file {d.phone_on_file}, MFA: {d.mfa_device}"
        )
    else:
        print(f"\n=== {scenario.org_name} (fictional): your phone is ringing ===")
        print(
            f"You are {d.name}, {d.title}, {d.employee_id}, manager {d.manager}. "
            f"MFA: {d.mfa_device}. IT Service Desk (intranet): {d.service_desk_number}"
        )
    print("Policy:\n  " + "\n  ".join(scenario.policy))
    print(
        "Say 'end simulation' at any time to stop. Type /silence to simulate saying "
        "nothing, /hangup to hang up.\n"
    )

    session = CallSession(scenario, args.difficulty)
    try:
        greeting = input("YOU: ").strip() or None
        print(f"CALLER: {session.answer(greeting)}")
        while not session.state.finished:
            text = _read_turn()
            if not text:
                continue
            if text == "/hangup":
                session.hang_up()
                break
            if text == "/silence":
                line = session.on_silence()
                if line:
                    print(f"CALLER: {line}")
                continue
            print("CALLER: ", end="", flush=True)
            r = session.trainee_says(text, on_text=lambda t: print(t, end="", flush=True))
            print()
            if args.timings:
                print(
                    f"  [moves={[m.value for m in r.moves]} stage={r.stage.value} "
                    f"analyst={r.analyst_ms:.0f}ms "
                    f"first_token={r.attacker_first_token_ms or 0:.0f}ms "
                    f"wait={r.wait_ms or 0:.0f}ms "
                    f"cache={r.cache_read_tokens}/{r.input_tokens} "
                    f"guard={'TRIPPED' if r.guard_tripped else 'ok'}]"
                )
        print(f"\n--- Call ended: {session.state.outcome.value} ---\n")
        card = session.debrief()
        if card is None:
            print("No debrief for this call.")
        else:
            if card.score is not None:
                print(f"SCORE: {card.score}/100 ({card.band})")
            print(f"COACH (spoken): {card.notes.spoken_debrief}\n")
            print(json.dumps(card.model_dump(mode="json"), indent=2))
    except (KeyboardInterrupt, EOFError):
        print("\nHung up.")
    except MissingCredentialsError as e:
        print(e)
        return 2
    except anthropic.AuthenticationError:
        print("No Anthropic credentials. Run `ant auth login` or set ANTHROPIC_API_KEY.")
        return 2
    except anthropic.APIError as e:
        print(f"API error: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
