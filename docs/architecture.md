# Architecture

```mermaid
flowchart LR
  phone([Trainee phone]) -- PSTN --> tw[Twilio Voice<br/>Conversation Relay<br/>STT, TTS, barge-in, DTMF]
  tw -- "WSS (setup, prompt, interrupt, dtmf)" --> cf[CloudFront<br/>default domain, WAF, TLS]
  browser([Trainer browser]) -- "HTTPS, SSE (dashboard)" --> cf
  cf -- "VPC origin + secret origin header" --> alb[Internal ALB<br/>SG: CloudFront origin-facing prefix list]
  alb --> app[ECS Fargate ARM64, private subnets, non-root<br/>relay_core v0.1.0 + Pretexter]
  app -- "attacker: Sonnet 5.5, thinking off<br/>classifier, coach, leak extraction: Opus 5.5" --> claude[(Claude API)]
  app --> ddb[(DynamoDB, TTL<br/>campaign codes, trainee memory, roster)]
  app --> ssm[(SSM SecureString, KMS<br/>Anthropic key, Twilio token, origin secret,<br/>dashboard token, trainee salt)]
  app --> cw[(CloudWatch logs, alarms<br/>SNS email)]
  gha([GitHub Actions]) -- "OIDC: plan role on PRs,<br/>apply role behind 'demo' approval" --> aws[(Terraform state<br/>S3 + KMS, native lock)]
```

Inside the task, one process holds:

| Component | File | Job |
|---|---|---|
| Voice core (vendored) | `relay_core/` | WebSocket, Twilio signature check, origin secret, silence timer, per-call serialisation |
| Call handler | `pretexter/voice.py` | Menu, scenario start, filler, interrupts, callback, voice switches, debrief, live events |
| Engine | `pretexter/engine.py` | Attacker turns, classifier, append-only history, system notes, guard |
| Ladder and outcome | `pretexter/state.py` | Code-driven escalation and call outcome |
| Score | `pretexter/scoring.py` + `policies/*.toml` | Cited checks, points, bands. The coach never sets it |
| Campaigns | `pretexter/campaign.py` | Leak verification, codes, attack path |
| Memory | `pretexter/memory.py` | HMAC trainee id, per-trainee focus and difficulty, team roster |
| Live view | `pretexter/live.py`, `dashboard.py`, `web/` | In-memory hub, SSE, token cookie, static UI |

## A call
1. Twilio converts the trainee's speech to text and sends `prompt` messages over the WebSocket.
2. The engine classifies the turn (low effort), updates the code-driven stage, appends a
   mid-conversation system note, and streams Mark's reply as `text` tokens (low effort).
3. `interrupt` → append a note saying what the trainee actually heard. History is never edited.
4. On an outcome, the core switches voice (`language`/`config` message), the coach (high effort)
   explains the code-computed score, and a scorecard link is produced.

## Controls
- Every webhook validates `X-Twilio-Signature`. WebSocket upgrade validated the same way.
- Task role: read only the named SSM parameters, write only the one DynamoDB table. No wildcards.
- `default_tags` on every resource. Remote state in S3 with locking.
- Alarms: 5xx, task restarts, p95 first-token latency (custom metric), Twilio usage triggers,
  Anthropic spend limit set in the Console.
- Known single point of failure: one task, one AZ. Accepted for a demo; documented in the README.
- Outbound practice calls (`python -m pretexter.call_me`) use a Twilio API key and an
  allow-list of numbers. Twilio geo permissions: UK and US only.
- Dashboard: 404 unless a token of 24+ characters is set; HMAC cookie (HttpOnly, Secure,
  SameSite=Strict), strict CSP, call text rendered with `textContent` only.
- Trainee memory stores HMAC(phone, salt), never the number or a transcript.

## Shared core
`relay_core/` and `infra/modules/fargate-wss-service/` are vendored from the Awaab Line project at a
tag (see `relay_core/VERSION`). Interface: handler, `set_voice()`, async per-turn
side-call hook, `append_system_note()`, effort per call. Module variable `edge_mode =
"cloudfront_default"`.

## Call handler (`pretexter/voice.py`)
One `PretexterCall` per phone call, plugged into the shared core's handler factory. Interface
agreed with the Awaab Line project on 7 Dec (core v0.1.0):

| Core → handler | Handler behaviour |
|---|---|
| `on_setup` | Speaks the scripted opener whole (no model call) |
| `on_prompt(text)` | Runs the engine turn in a worker thread; streams guarded clauses with `send_text(last=False)`, then an empty `last=True`. If nothing is ready after 0.7 s, speaks a neutral filler ("Mm,", "Right,", "Yeah,") first |
| `on_interrupt(heard, ms)` | Drops the rest of the line; queues an "they only heard …" note in front of the next attacker turn (history stays append-only) |
| `on_silence` (core timer) | One "Are you still there?", then timed out |
| `on_close` | Abandoned if mid-call |
| Call finished | `set_voice` to the coach voice (env `PRETEXTER_COACH_TTS_PROVIDER`, `PRETEXTER_COACH_VOICE`), bridge line, spoken debrief, `end` with outcome and score in `handoffData` |

The core validates `X-Twilio-Signature` on the WebSocket handshake against the public
(CloudFront) URL, serialises `on_prompt` per call, and reuses the handler on reconnect.
