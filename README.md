# Pretexter

**An AI social engineer rings your IT help desk. Can your team hold the line?**

Pretexter is a phone line where service desk staff practise against a voice AI attacker who
wants a password reset, a new MFA device or a one-time code. Code drives the pressure up an
escalation ladder. The trainee can verify the caller by ringing the number on file, and the
genuine colleague answers in a different voice. The moment the call ends, a coach explains a
score that code computed against a cited verification policy (NIST SP 800-63B-4, CISA, NCSC).

Pretexter is a Twilio Voice AI Hackathon entry (Track 2, Voice-First NPC), licensed Apache-2.0.

Help desk social engineering is how many recent breaches started. CISA's advisory AA23-320A
describes attackers calling IT help desks to get MFA reset. Most help desk training is still
slides and a quiz. Pretexter makes it a phone call.

## Try it

- **Call:** **+1 877 306 2981** (US toll-free). Choose a scenario from the keypad menu. Say
  "end simulation" at any time to stop.
- **Watch:** the attacker's-eye dashboard at `https://<distribution>.cloudfront.net/dashboard`.
  The access key is in the Devpost testing notes.
- **From outside the US:** press **Call me** on the dashboard to ring an allow-listed number
  ([docs/dashboard.md](docs/dashboard.md)), or run `python -m pretexter.call_me +44...`
  ([docs/first-call.md](docs/first-call.md)).

## What it does

| | |
|---|---|
| **Five scenarios** | Four where you are the help desk: a finance director with a new phone, a CEO's assistant, a contractor who needs VPN access, and a fake security incident. One where you are an employee called by "IT support". Teams can add their own JSON packs ([docs/scenarios.md](docs/scenarios.md)). |
| **A persona that holds** | Claude plays the caller. Code moves it up a ladder (rapport, urgency, authority, frustration, last ditch, give up) using mid-call system notes. It never breaks character: 59 of 60 simulated calls stayed in character, including jailbreak attempts, and the one break led to a guard fix. |
| **Real callback** | Say "I'll call you back on the number on file", or press 9. The line goes to a narrator, then the *genuine* colleague answers in a different voice: "What? I never rang you." Ring the number the caller gave you instead, and the attacker picks up. |
| **Kill chain campaign** | Call 1: fake IT calls *you* and fishes for details. Call 2: the attacker rings the help desk as you, armed with exactly what you leaked. Code checks every leaked fact against your own words before the attacker can use it ([docs/kill-chain.md](docs/kill-chain.md)). |
| **Instant, cited debrief** | The score is computed in code from a policy file in which every check cites a published source ([docs/scoring.md](docs/scoring.md)). A coach speaks the summary before you hang up, and a written scorecard follows. |
| **Attacker's-eye dashboard** | A live web view: ladder stage, transcript with each turn's move labels, the dossier from call 1, flagged disclosures, policy checks ticking as you go, and the final score ([docs/dashboard.md](docs/dashboard.md)). |
| **Adaptive memory** | Pretexter remembers which tactic gets each trainee (a salted hash of their number, never the number) and aims the next call at it. A team page shows trends and weak spots ([docs/memory.md](docs/memory.md)). |

## How it works

```mermaid
flowchart LR
  phone([Trainee phone]) -- PSTN --> tw[Twilio Voice<br/>Conversation Relay<br/>STT, TTS, barge-in, DTMF]
  tw -- "WSS (setup, prompt, interrupt, dtmf)" --> cf[CloudFront<br/>WAF, TLS]
  browser([Trainer browser]) -- HTTPS, SSE --> cf
  cf -- "VPC origin + secret header" --> alb[Internal ALB<br/>private subnets]
  alb --> app[ECS Fargate ARM64<br/>relay_core + Pretexter]
  app -- "attacker: Sonnet 5.5, thinking off<br/>classifier, coach: Opus 5.5" --> claude[(Claude API)]
  app --> ddb[(DynamoDB<br/>campaigns, trainee memory, TTL)]
  app --> ssm[(SSM SecureString<br/>keys, tokens, salt)]
  app --> cw[(CloudWatch<br/>logs, alarms, SNS)]
```

How one turn goes:
1. Conversation Relay transcribes the trainee and sends a `prompt`.
2. Opus 5.5 classifies the turn into policy moves (for example `required_callback_on_file` or
   `accepted_weak_verification`), running in parallel with the attacker's stream.
3. Code updates the ladder and outcome and appends a system note. History is append-only.
4. The attacker's reply (Sonnet 5.5, thinking off) streams back clause by clause. A regex guard
   checks each clause for character breaks and real organisation names. If the model is slow, a
   filler ("Mm,") covers the gap.
5. On barge-in, Twilio's `interrupt` makes code record what the trainee actually heard.
6. At the end, a mid-call voice switch hands over to the coach. The score comes from
   `scoring.py`, never from the model.

Measured on live calls from the UK to us-east-1, the trainee waits 1.1 to 1.6 s between
finishing speaking and hearing the attacker. In simulation, the wait is p50 1.4 s and p95
1.8 s ([docs/g0-results.md](docs/g0-results.md)).

Twilio features used: Conversation Relay (streaming text tokens, barge-in `interrupt`, DTMF,
mid-call `language` voice switching for the coach and the genuine colleague, turn detection,
`end` with handoff data), TwiML `<Connect>` with custom parameters, request signature
validation, and the REST API for outbound practice calls.

## Safety by design

- **Fictional only.** Everything is set at Brackenfield Freight, with Ofcom drama-range
  `07700 900xxx` numbers and `.example` domains. A deny list blocks real organisation names in
  every attacker line.
- **Packs are data, not instructions.** Scenario packs are validated by a schema and safety rules,
  and callers can only choose packs that are loaded on the server.
- **Code decides what matters.** The ladder, the score, the callback target, which leaked facts
  are real, and the next call's focus are all decided in code. Models only propose and narrate.
- **Easy to stop.** "End simulation" stops the call immediately and is checked before any model
  call. Pressure stays verbal: no threats or personal remarks.
- **No voice cloning, no real targets.** Outbound calls only ring allow-listed numbers.
- **Infrastructure:**
  - Internal ALB with no public IP.
  - WAF with rate limits.
  - Twilio signature and origin-secret checks.
  - Secrets in SSM SecureString.
  - GitHub OIDC deploys with no stored keys, and an approval gate before apply.
  - Pinned Terraform, providers and Actions (HashiCorp HCSEC-2026-64).
  - gitleaks in CI.

## Run it locally

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
pytest                                   # 143 offline tests, no API calls
ant auth login                           # or: export ANTHROPIC_API_KEY=...
python -m pretexter.cli --difficulty 2   # text mode: you play the help desk
python -m pretexter.simulate --runs 2    # simulated trainees plus a judge model
python -m pretexter.scenario list
# Voice: see docs/first-call.md (tunnel plus Twilio number). Signatures off only for local tests.
VALIDATE_TWILIO_SIGNATURES=false PRETEXTER_DASHBOARD_TOKEN=$(openssl rand -hex 20) \
  uvicorn --factory pretexter.server:create --port 8080
```

Deploying to AWS (Terraform, gated GitHub Actions, about $75 to $80 a month):
[docs/deploy.md](docs/deploy.md).

## Repository map

| Path | What |
|---|---|
| `pretexter/engine.py`, `state.py`, `prompts.py`, `guard.py` | One call: classify, update the ladder, steer, stream, guard |
| `pretexter/voice.py`, `server.py` | Conversation Relay handler: menu, campaigns, callbacks, coach voice, timings |
| `pretexter/scoring.py`, `policies/*.toml` | Code-computed score from a cited policy |
| `pretexter/campaign.py`, `campaigns/`, `scenarios/` | Kill chain, fact verification, scenario packs |
| `pretexter/live.py`, `dashboard.py`, `web/` | Live attacker's-eye dashboard and team page |
| `pretexter/memory.py` | Adaptive trainee memory |
| `relay_core/`, `infra/modules/` | Shared voice core and Terraform module, vendored from Awaab Line at a tag |
| `infra/bootstrap`, `infra/envs/demo` | State bucket, OIDC roles; the demo stack |
| `docs/` | [architecture](docs/architecture.md), [decisions](docs/decisions.md), [PRD](docs/prd.md), [demo script](docs/demo-script.md), [Devpost text](docs/devpost.md) |

## Known limits

- One Fargate task in one region: a single point of failure, accepted for the demo. The live
  dashboard is held in memory in that one process.
- No sign-in yet, so a phone number stands in for a trainee's identity.
- English (UK voices) only.
