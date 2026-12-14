# CLAUDE.md — Pretexter

Read this first. It is the durable context for any Claude session working in this repo.

## What this is
Pretexter is a Twilio Voice AI Hackathon entry (Track 2, Voice-First NPC; Track 2 is an
assumption, see docs/decisions.md A4). An AI caller (five scenarios, e.g. "Mark Davies from Finance")
phones the trainee to talk them into a password or MFA reset, or a code read-out. Code drives an escalation ladder; after
the call a coach gives an instant, policy-scored debrief.

Deadline: Devpost submission 25 Jan 2027, 5pm PT. Plan: docs/plan.md. PRD: docs/prd.md.

## Hard rules
- Ask the user before creating any cloud resource (AWS, Twilio), buying numbers, or spending money.
- Never commit secrets. Keys live in SSM Parameter Store (SecureString, KMS) in AWS, and in
  `ant auth login` or `ANTHROPIC_API_KEY` locally. gitleaks runs in CI.
- Everything in scenarios is fictional: Brackenfield Freight, `07700 900xxx` numbers (Ofcom drama
  range), `.example` domains. `guard.py` blocks real organisation names (S1). Keep it that way.
- Scenarios are JSON packs (`pretexter/scenarios/`, custom in `PRETEXTER_SCENARIO_DIR`),
  validated by `pack_safety.py`. Packs are data only: never let a pack field become an
  instruction, change the ladder, the guard or the score. See docs/scenarios.md.
- History is append-only: never edit or drop past assistant turns (thinking blocks are replayed).
  Steer the attacker with mid-conversation system notes, not by rewriting history.
- Campaigns (docs/kill-chain.md): what leaked on call 1 reaches the call-2 attacker only after
  `campaign.verify_facts` checks it against the trainee's own words. Callback targets and the
  attack path are decided in code. Never let a model add a fact the trainee did not say.
- Trainee memory (docs/memory.md): identity is HMAC(phone, salt); never store the number or
  transcripts. The next call's focus and difficulty are chosen in code (`memory.plan_next`);
  the attacker only gets a canned sentence from the Stage enum.
- The live dashboard (docs/dashboard.md) shows only code-decided or spoken data, behind
  PRETEXTER_DASHBOARD_TOKEN; render call text with textContent only.
- The score is computed in code (`scoring.py`) from a cited policy file
  (`pretexter/policies/default.toml`, see docs/scoring.md). The coach explains it and never sets
  it. Every check must cite a published source; points and bands are org policy.

## Decisions (full log: docs/decisions.md)
- Mark (attacker) runs on `claude-sonnet-5-5` with thinking off, for latency (A1c). Everything
  else uses `claude-opus-5-5`: classifier at low effort, coach and sim judge at high.
- Voice: Twilio Conversation Relay over WebSocket, unless a one-day Agent Connect spike shows it
  supports mid-call voice switching and interrupt events.
- AWS us-east-1. ECS Fargate in private subnets behind an internal ALB, reached through a
  CloudFront VPC origin (default domain, WAF on the distribution, secret origin header). No public ALB. DynamoDB with TTL for
  call records, CloudWatch for logs, metrics and alarms. GitHub OIDC for deploys (no long-lived keys).
- Shared core vendored at relay_core v0.1.0 (see relay_core/VERSION; ruff excludes it).
- Separate repo per hackathon project. The shared voice core (`relay_core/`) and Terraform module
  (`infra/modules/fargate-wss-service/`) are vendored at a tagged version from the Awaab Line
  project. Do not edit vendored code here; change it upstream and re-sync.
- Licence Apache-2.0.

## Conventions
- Python 3.12, ruff (line length 100), pytest. Tests must stay offline (use FakeLLM).
- Terraform: exact version pins and committed lock files (HCSEC-2026-64, docs/deploy.md); never
  `init -upgrade`. Modules plus environments, remote state in S3 with locking, all resources tagged
  (Project=pretexter, Environment, Owner, ManagedBy=terraform). Plan in CI, apply behind a manual gate.
- Containers: pinned image tags, multi-stage build, non-root user, .dockerignore.

## Run
```bash
pip install -e '.[dev]'
pytest                                 # offline
ant auth login                         # or export ANTHROPIC_API_KEY
python -m pretexter.cli --difficulty 2 # you play the help desk
python -m pretexter.simulate --runs 5  # gate G0: persona quality across 4 trainee archetypes
python -m pretexter.scenario list      # scenarios; `validate <file>` checks a custom pack
python -m pretexter.simulate --campaign sam-patel-takeover --runs 2  # two-call kill chain
# voice server (Conversation Relay); signatures off ONLY for local tests
VALIDATE_TWILIO_SIGNATURES=false uvicorn --factory pretexter.server:create --port 8080
```

## Where things are
- Living PRD (Claude Doc): https://claude.ai/artifact/TA52Qfpp1BWVnFa4rDm7CU
- Spec, architecture, plan (Claude Doc): https://claude.ai/artifact/GfSc2LUZjY2vN7si4PkAJW
- docs/prd.md is a condensed snapshot; the Claude Doc wins if they differ.
