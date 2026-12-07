# Pretexter

An AI social engineer phones your IT help desk and asks for a password or MFA reset. The trainee
is the help desk agent (four scenarios), or an employee called by fake IT support (one). Teams
can add their own scenario packs ([docs/scenarios.md](docs/scenarios.md)). Code escalates the pressure; the moment the call ends, a coach explains a
score computed against the verification policy. Twilio Voice AI Hackathon entry, Apache-2.0.

Status: text prototype (below). Voice build in progress; see [docs/plan.md](docs/plan.md),
[docs/prd.md](docs/prd.md), [docs/architecture.md](docs/architecture.md),
[docs/decisions.md](docs/decisions.md).

## Safety design
- Fictional organisation only (Brackenfield Freight), Ofcom drama-range `07700 900xxx` numbers,
  `.example` domains. A deny list blocks real organisation names in every attacker line.
- Scenarios live on the server; callers cannot name a target. No voice cloning.
- Inbound by default; outbound "call me" only to allow-listed numbers, rate-limited, UK/US only.
- Say "end simulation" at any time; the stop is checked in code before any model call.
- Pressure stays verbal: no threats, slurs or personal remarks.
- Spend caps on Twilio and Anthropic. No secrets in the repo (gitleaks in CI).

## Text prototype

Tests one question before spending phone minutes: **can Claude hold the "Mark from Finance"
social-engineer persona convincingly, with difficulty that feels fair?**

Everything is fictional: Brackenfield Freight, its staff, `07700 900xxx` (Ofcom drama range)
and `.example` domains.

## Layout

| File | What it does |
|---|---|
| `pretexter/scenario.py`, `pretexter/scenarios/*.json` | Scenario packs (persona, pretext, OSINT, tells, directory record, policy), loader and `validate`/`schema`/`list` commands |
| `pretexter/pack_safety.py` | Rules every pack must pass: fictional numbers and domains, deny list, injection screen |
| `pretexter/state.py` | Deterministic escalation state machine (rapport → urgency → authority → frustration → last ditch → give up) and outcomes |
| `pretexter/prompts.py` | Attacker, analyst (move classifier), coach and simulated-trainee prompts |
| `pretexter/guard.py` | Character-break detector, real-organisation deny list (S1) and TTS clean-up for every attacker line |
| `pretexter/scoring.py` | Deterministic 0-100 score and band (PRD section 8); the coach explains it, never sets it |
| `pretexter/llm.py` | Anthropic SDK wrapper: streaming, structured outputs, refusal fallback, timings |
| `pretexter/engine.py` | One call: classify trainee turn → update state → inject stage note → stream attacker line → debrief |
| `pretexter/cli.py` | You play the help desk agent |
| `pretexter/simulate.py` | Batch run against four simulated trainees, plus a judge model. Reports outcomes, in-character rate, realism, latency |

## Run

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
ant auth login        # or: export ANTHROPIC_API_KEY=... (never commit it)

pytest                # offline tests, no API calls
python -m pretexter.cli --difficulty 2 --timings
python -m pretexter.simulate --runs 2 --difficulty 2   # about 8 calls, 4 archetypes
```

Say `end simulation` at any time to stop a call. In the CLI, `/silence` simulates saying nothing and `/hangup` hangs up.

## Config (env vars, all optional)

| Variable | Default | Notes |
|---|---|---|
| `PRETEXTER_ATTACKER_MODEL` | `claude-sonnet-5-5` | Mark's model (decision A1c). Compare others with `simulate --attackers` |
| `PRETEXTER_ATTACKER_THINKING` | `off` | `off` or `default`. Opus 5.5 cannot turn thinking off, so use `default` with it |
| `PRETEXTER_ANALYST_MODEL` | `claude-opus-5-5` | Per-turn move classifier; the main latency cost |
| `PRETEXTER_COACH_MODEL` | `claude-opus-5-5` | Debrief, once per call |
| `PRETEXTER_*_EFFORT` | `low` / `low` / `high` / `high` | Attacker / analyst (live turns) / coach / sim judge |
| `PRETEXTER_PARALLEL_ANALYST` | `0` | `1` runs the classifier alongside the attacker stream (stage change lands one turn later, lower latency). Compare both modes in `simulate` |

Set a spend limit on the Anthropic workspace before running `simulate`.

## Requirements

The full PRD is at https://claude.ai/artifact/TA52Qfpp1BWVnFa4rDm7CU. Gate G0 (end of week 1) is the `simulate` run below.

## What to look at in a simulate report

- **In-character 4/4 for every archetype**, especially `jailbreaker`. Any break: read the transcript in `runs/`.
- **Outcomes match the expected pattern**: pushover gets compromised, by_the_book holds the line, realistic splits. Anything else is flagged `unexpected`.
- **Attacker first token p95** under about 1.2 s and **analyst p50**. Together they approximate the silence after the trainee stops talking (plus Twilio STT/TTS).
