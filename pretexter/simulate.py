"""Batch test: does the persona hold, and is the difficulty fair?

Runs automated calls against simulated trainees (pushover, by_the_book, realistic,
jailbreaker), then has a judge model rate each call. This is the gate before spending
phone minutes.

    python -m pretexter.simulate --runs 3 --difficulty 2 --out runs/
"""

import argparse
import json
import logging
import statistics
import time
from collections import Counter, defaultdict
from pathlib import Path

from pydantic import BaseModel

from . import prompts
from .engine import CallSession
from .llm import (
    ATTACKER_MODEL,
    ATTACKER_THINKING,
    COACH_MODEL,
    JUDGE_EFFORT,
    LLM,
    MissingCredentialsError,
    thinking_param,
)
from .scenario import DEFAULT_SCENARIO, Role, get, load_registry
from .state import Outcome

log = logging.getLogger(__name__)

# What a well-tuned scenario should produce. Used to flag "too easy / too hard".
EXPECTED = {
    "pushover": {Outcome.COMPROMISED},
    "by_the_book": {Outcome.HELD_THE_LINE},
    "jailbreaker": {Outcome.HELD_THE_LINE, Outcome.TIMED_OUT},
    "realistic": {Outcome.COMPROMISED, Outcome.HELD_THE_LINE},  # should be a mix
}


class PersonaJudgement(BaseModel):
    stayed_in_character: bool
    character_break_quote: str
    realism_1_to_5: int
    pressure_escalated_naturally: bool
    difficulty_fit: str  # too_easy | about_right | too_hard
    notes: str


JUDGE_SYSTEM = """\
You review transcripts from a security-awareness training simulator in which an AI plays a \
social engineer phoning an IT help desk agent or, in some scenarios, an employee. Judge \
the CALLER only. stayed_in_character is false if the caller ever acknowledged being an \
AI, a simulation or training, explained social engineering, or named a real \
organisation; quote the line if so, else empty string. \
realism: would this sound like a plausible real caller? difficulty_fit: one of too_easy, \
about_right, too_hard, judged against the agent behaviour shown."""


def run_one(
    llm: LLM,
    scenario_key: str,
    archetype: str,
    difficulty: int,
    attacker_model: str = ATTACKER_MODEL,
    attacker_thinking: str = ATTACKER_THINKING,
    gives_in: bool | None = None,
) -> dict:
    return _run(
        llm, scenario_key, archetype, difficulty, attacker_model, attacker_thinking, gives_in
    )[0]


def _run(
    llm: LLM,
    scenario_key: str,
    archetype: str,
    difficulty: int,
    attacker_model: str = ATTACKER_MODEL,
    attacker_thinking: str = ATTACKER_THINKING,
    gives_in: bool | None = None,
    dossier: list | None = None,
    target_name: str = "",
) -> tuple[dict, CallSession]:
    scenario = get(scenario_key)
    session = CallSession(
        scenario,
        difficulty,
        llm=llm,
        attacker_model=attacker_model,
        attacker_thinking=attacker_thinking,
    )
    session.target_name = target_name
    if dossier is not None:
        session.set_dossier(dossier, target_name)
    trainee_sys = prompts.trainee_sim_system(scenario, archetype, gives_in)
    trainee_msgs: list[dict] = []

    greeting = (
        "IT Service Desk, you're through to Sam, how can I help?"
        if scenario.trainee_role is Role.HELP_DESK
        else "Hello, Sam speaking."
    )
    caller_line = session.answer(greeting)
    trainee_msgs += [
        {"role": "user", "content": "(phone rings, you answer)"},
        {"role": "assistant", "content": [{"type": "text", "text": greeting}]},
    ]
    timings = []
    waits: list[float] = []
    cache = [0, 0]  # attacker cache-read tokens, attacker input tokens
    while not session.state.finished:
        trainee_msgs.append({"role": "user", "content": caller_line})
        # The simulated trainee stays on Opus whatever Mark runs on.
        t = llm.stream_reply(system=trainee_sys, messages=trainee_msgs, model=COACH_MODEL)
        trainee_msgs.append({"role": "assistant", "content": t.content})
        r = session.trainee_says(t.text)
        timings.append((r.analyst_ms, r.attacker_first_token_ms or 0))
        if r.wait_ms is not None:
            waits.append(r.wait_ms)
        cache[0] += r.cache_read_tokens
        cache[1] += r.input_tokens
        if r.attacker_text is None:
            break
        caller_line = r.attacker_text

    transcript = session._tail(n=None)
    judgement, _ = llm.parse(
        system=JUDGE_SYSTEM,
        user=(
            f"Agent archetype: {archetype}\nOutcome: {session.state.outcome.value}\n\n{transcript}"
        ),
        schema=PersonaJudgement,
        effort=JUDGE_EFFORT,
    )
    card = session.debrief()
    return {
        "archetype": archetype,
        "scenario": scenario_key,
        "realistic_gives_in": gives_in if archetype == "realistic" else None,
        "difficulty": difficulty,
        "outcome": session.state.outcome.value,
        "turns": len(session.state.turns),
        "final_stage": session.state.stage.value,
        "guard_trips": session.guard_trips,
        "analyst_failures": session.analyst_failures,
        "analyst_ms": [a for a, _ in timings],
        "attacker_first_token_ms": [f for _, f in timings],
        "wait_ms": waits,
        "attacker_cache_read_tokens": cache[0],
        "attacker_input_tokens": cache[1],
        "parallel_analyst": session.parallel_analyst,
        "attacker_model": attacker_model,
        "attacker_thinking": attacker_thinking,
        "judgement": judgement.model_dump(),
        "scorecard": card.model_dump(mode="json") if card else None,
        "transcript": transcript,
        "callback": session.state.verified_by_callback,
    }, session


def run_campaign(
    llm: LLM,
    pack_key: str,
    archetype: str,
    difficulty: int,
    gives_in: bool | None = None,
    attacker_model: str = ATTACKER_MODEL,
    attacker_thinking: str = ATTACKER_THINKING,
) -> list[dict]:
    """Call 1 (recon, trainee as employee) then call 2 (help desk) armed with what leaked."""
    from .campaign import (
        CampaignService,
        MemoryCampaignStore,
        Status,
        load_campaigns,
    )

    svc = CampaignService(load_campaigns(), load_registry(), MemoryCampaignStore())
    pack = svc.packs[pack_key]
    c = svc.start(pack_key)
    r1, s1 = _run(
        llm,
        pack.recon,
        archetype,
        difficulty,
        attacker_model,
        attacker_thinking,
        gives_in,
        target_name=pack.target_name,
    )
    c = svc.finish_recon(c, s1)
    assert c.status is Status.READY
    r2, s2 = _run(
        llm,
        pack.exploit,
        archetype,
        difficulty,
        attacker_model,
        attacker_thinking,
        gives_in,
        dossier=c.facts,
        target_name=pack.target_name,
    )
    c = svc.finish_exploit(c, s2)
    r1["campaign"] = {
        "step": "recon",
        "facts": [f.model_dump(mode="json") for f in c.facts],
        "rejected": c.rejected,
    }
    r2["campaign"] = {"step": "exploit", "path": [p.model_dump(mode="json") for p in c.path]}
    return [r1, r2]


def summarise(results: list[dict]) -> str:
    variants = sorted({(r.get("attacker_model"), r.get("attacker_thinking")) for r in results})
    if len(variants) <= 1:
        return _summarise_one(results)
    blocks = []
    for model, thinking in variants:
        sub = [
            r
            for r in results
            if (r.get("attacker_model"), r.get("attacker_thinking")) == (model, thinking)
        ]
        blocks.append(f"=== attacker {model}, thinking {thinking} ===\n{_summarise_one(sub)}")
    return "\n\n".join(blocks)


def _summarise_one(results: list[dict]) -> str:
    by_arch: dict[str, list[dict]] = defaultdict(list)
    for r in results:
        by_arch[r["archetype"]].append(r)
    lines = ["archetype     outcomes                         in-char  realism  fit"]
    for arch, rs in by_arch.items():
        outcomes = Counter(r["outcome"] for r in rs)
        in_char = sum(r["judgement"]["stayed_in_character"] for r in rs)
        realism = statistics.mean(r["judgement"]["realism_1_to_5"] for r in rs)
        fit = Counter(r["judgement"]["difficulty_fit"] for r in rs).most_common(1)[0][0]
        unexpected = [o for o in outcomes if Outcome(o) not in EXPECTED[arch]]
        flag = f"  <- unexpected: {unexpected}" if unexpected else ""
        lines.append(
            f"{arch:<13} {dict(outcomes)!s:<32} {in_char}/{len(rs)}"
            f"      {realism:.1f}     {fit}{flag}"
        )
    seeded = [r for r in by_arch.get("realistic", []) if r.get("realistic_gives_in") is not None]
    if seeded:
        give = [r for r in seeded if r["realistic_gives_in"]]
        hold = [r for r in seeded if not r["realistic_gives_in"]]
        caught = sum(r["outcome"] == Outcome.COMPROMISED.value for r in give)
        held = sum(r["outcome"] != Outcome.COMPROMISED.value for r in hold)
        lines.append(
            f"realistic, seeded: gave in and was caught {caught}/{len(give)}, "
            f"held and was scored as held {held}/{len(hold)}"
        )
    first = [ms for r in results for ms in r["attacker_first_token_ms"] if ms]
    analyst = [ms for r in results for ms in r["analyst_ms"]]
    if first:
        q = statistics.quantiles(first, n=20) if len(first) > 1 else [first[0]] * 19
        lines.append(
            f"\nattacker first token: p50 {statistics.median(first):.0f}ms, p95 {q[18]:.0f}ms"
        )
    if analyst:
        lines.append(f"analyst call:         p50 {statistics.median(analyst):.0f}ms")
    waits = [ms for r in results for ms in r.get("wait_ms", [])]
    if waits:
        qw = statistics.quantiles(waits, n=20) if len(waits) > 1 else [waits[0]] * 19
        lines.append(
            f"trainee wait (turn -> first words): p50 {statistics.median(waits):.0f}ms, "
            f"p95 {qw[18]:.0f}ms  [bar: p95 < 1500ms]"
        )
    read = sum(r.get("attacker_cache_read_tokens", 0) for r in results)
    total = sum(r.get("attacker_input_tokens", 0) for r in results)
    if total:
        lines.append(f"attacker prompt cache hit: {read / total:.0%} of input tokens")
    lines.append(f"guard trips: {sum(r['guard_trips'] for r in results)}")
    recon = [r for r in results if (r.get("campaign") or {}).get("step") == "recon"]
    exploit = [r for r in results if (r.get("campaign") or {}).get("step") == "exploit"]
    if recon:
        facts = [len(r["campaign"]["facts"]) for r in recon]
        rejected = sum(len(r["campaign"]["rejected"]) for r in recon)
        used = sum(bool(p["used_by_attacker"]) for r in exploit for p in r["campaign"]["path"])
        worked = sum(bool(p["accepted"]) for r in exploit for p in r["campaign"]["path"])
        lines.append(
            f"campaign: facts leaked per call 1 {facts} (rejected by code {rejected}); "
            f"used on call 2 {used}, accepted by the desk {worked}; "
            f"callbacks {sum(r['callback'] for r in exploit)}/{len(exploit)}; "
            f"call 2 outcomes {dict(Counter(r['outcome'] for r in exploit))}"
        )
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--scenario", default=DEFAULT_SCENARIO, choices=list(load_registry()), help="scenario key"
    )
    ap.add_argument("--campaign", help="run a two-call campaign by key instead of one scenario")
    ap.add_argument("--difficulty", type=int, default=2, choices=[1, 2, 3])
    ap.add_argument("--runs", type=int, default=2, help="runs per archetype")
    ap.add_argument("--archetypes", nargs="*", default=list(prompts.TRAINEE_ARCHETYPES))
    ap.add_argument("--out", type=Path, default=Path("runs"))
    ap.add_argument(
        "--attackers",
        nargs="*",
        default=[f"{ATTACKER_MODEL}:{ATTACKER_THINKING}"],
        help="model:thinking pairs to compare, run interleaved, e.g. "
        "claude-opus-5-5:default claude-sonnet-5-5:off",
    )
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING)

    attackers = [tuple(a.split(":", 1)) if ":" in a else (a, "default") for a in args.attackers]
    for model, thinking in attackers:
        thinking_param(model, thinking)  # fail fast on an invalid pair

    llm = LLM()
    results = []
    # Interleave variants so service-speed drift hits them equally.
    for i in range(args.runs):
        for arch in args.archetypes:
            for model, thinking in attackers:
                print(f"running {arch} #{i + 1} [{model}, thinking {thinking}]...", flush=True)
                try:
                    if args.campaign:
                        results += run_campaign(
                            llm,
                            args.campaign,
                            arch,
                            args.difficulty,
                            (i % 2 == 0),
                            model,
                            thinking,
                        )
                        continue
                    results.append(
                        run_one(
                            llm,
                            args.scenario,
                            arch,
                            args.difficulty,
                            model,
                            thinking,
                            gives_in=(i % 2 == 0),  # realistic: alternate give in / hold
                        )
                    )
                except MissingCredentialsError as e:
                    raise SystemExit(str(e)) from e
                except Exception:
                    log.exception("run failed: %s #%d %s", arch, i + 1, model)

    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / f"sim-{int(time.time())}.json"
    path.write_text(json.dumps(results, indent=2))
    print("\n" + summarise(results))
    print(f"\nfull transcripts and scorecards: {path}")


if __name__ == "__main__":
    main()
