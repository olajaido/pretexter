# Decision log

Append new decisions at the bottom. Do not rewrite old ones; supersede them.

| # | Date | Decision | Status | Why |
|---|---|---|---|---|
| A1 | 2026-12-07 | `claude-opus-5-5` for all calls | Confirmed by user | Best persona quality; one model keeps evals simple |
| A1b | 2026-12-07 | Effort low on live turns (attacker, classifier), high for coach and judge | Confirmed by user | Voice latency budget; offline calls can think longer |
| A2 | 2026-12-07 | Conversation Relay, unless a one-day Agent Connect spike passes | Assumed | Need mid-call voice switch and interrupt events; CR has both |
| A3 | 2026-12-07 | Own repo, Apache-2.0, GitHub OIDC, us-east-1 | Confirmed by user | Hackathon needs a public OSS repo; OIDC avoids static keys |
| A4 | 2026-12-07 | Enter Track 2 (Voice-First NPC) | Assumed | Mark is a persona; the help desk agent is the player |
| A5 | 2026-12-07 | CloudFront default domain, WAF on distribution, ALB locked to CloudFront | Confirmed by user | No owned domain needed; still TLS and WAF |
| D1 | 2026-12-07 | Escalation ladder is code-driven, not model-driven | Decided | Fair, repeatable difficulty; testable offline |
| D2 | 2026-12-07 | Append-only history; steer with mid-conversation system notes | Decided | Thinking blocks must replay unchanged; no prompt rewriting |
| D3 | 2026-12-07 | Score computed in code; coach only explains | Decided | Deterministic, auditable, no LLM drift in grades |
| D4 | 2026-12-07 | Shared voice core vendored at a tag from Awaab Line | Decided | Separate repos, no runtime coupling, one source of truth |
| D5 | 2026-12-07 | Fictional org, Ofcom drama numbers, real-org deny list | Decided | Safety: the tool must not rehearse attacks on real firms |
| A1c | 2026-12-07 | Mark (attacker) on `claude-sonnet-5-5`, thinking off; classifier, coach, judge and simulated trainee stay on Opus 5.5 | Decided from G0 run 3 (user chose "test, then decide") | Interleaved A/B, 12 calls each: trainee wait p95 1.25 s vs 2.86 s (Opus cannot turn thinking off), realism 4.83 vs 4.92. Supersedes A1 for the attacker only |
| D6 | 2026-12-07 | Vendor relay_core v0.1.0 and its Terraform modules; CloudFront VPC origin to an internal ALB (supersedes the public-ALB-plus-prefix-list part of A5) | Decided (Awaab Line thread owns the core) | No public ALB at all; WebSockets over VPC origins supported since May 2026 |
| A1d | 2026-12-07 | Spoken debrief: separate streamed call at low effort; written scorecard stays at high effort and completes after hang-up | Decided after live call 2 (21.7 s dead air) | Trainee hears the coach within a few seconds; written card quality unchanged. Refines A1b |
| D7 | 2026-12-07 | Scoring rules move to a cited policy file (`pretexter/policies/default.toml`, override with `PRETEXTER_POLICY`); every check cites NIST, CISA or NCSC; security questions score 0; compromised calls always band "Compromised"; held calls under 60 band "Held, with gaps" | Confirmed by user (card) | Checks come from recognised guidance; weights stay a tunable org policy because no standard sets points. Details: docs/scoring.md. Refines D3 |
| D8 | 2026-12-07 | Scenarios are JSON packs validated by a pydantic schema and safety rules; 5 built-ins incl. a role-reversed employee scenario with its own cited policy; callers pick by keypad menu unless `PRETEXTER_SCENARIO` is set; custom packs from `PRETEXTER_SCENARIO_DIR`; no web upload or sign-in until after the hackathon | Confirmed by user | More practice variety without weakening S1/S2: packs are data in fixed templates. Details: docs/scenarios.md |
| D9 | 2026-12-09 | Upgrade A: two-call kill chain campaigns (recon call to an employee, then a help desk call as that employee armed with verified leaks) and a real callback (number on file reaches the genuine person in another voice; the caller's own number reaches the attacker). Leaks, callback targets and the attack path are decided in code; models only propose and narrate | Confirmed by user (A, B, C plan; A first) | Mirrors the real Scattered Spider / SLH playbook; no competitor shows chained calls. Details: docs/kill-chain.md |
| D10 | 2026-12-13 | AWS demo stack: bootstrap (KMS state bucket, native S3 lock, GitHub OIDC plan/apply roles) run by the owner; envs/demo applied only by CI in the approval-gated `demo` environment; campaigns in DynamoDB (TTL, PITR); secrets put into SSM by the owner, never in state; ARM64 Fargate 0.5 vCPU | Proposed, awaiting owner go-ahead on cost (~$75-80/month) | Matches A3/A5/D6; no long-lived keys; cost dominated by NAT + ALB. Runbook: docs/deploy.md |
