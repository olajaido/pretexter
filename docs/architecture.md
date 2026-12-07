# Architecture

```
Trainee phone ──PSTN──▶ Twilio Voice ──Conversation Relay (STT/TTS)──WSS──▶ CloudFront (*.cloudfront.net, WAF)
                                                                             │  secret origin header
                                                                             ▼
                                                    ALB (ingress: CloudFront prefix list only)
                                                                             │
                                                     ECS Fargate task, private subnets, non-root
                                                     relay_core (vendored) + pretexter engine
                                                       │            │             │
                                              Claude API      DynamoDB (TTL)   SSM SecureString (KMS)
                                            claude-opus-5-5    call records     Anthropic key, Twilio
                                                                                auth token, origin secret
                                                     CloudWatch logs, metrics, alarms
```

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
- Call-me endpoint (FR-10): allow-listed numbers, WAF rate limits per IP, Twilio geo permissions
  UK and US only.

## Shared core
`relay_core/` and `infra/modules/fargate-wss-service/` are vendored from the Awaab Line project at a
tag (see `relay_core/VERSION` once synced). Interface: handler, `set_voice()`, async per-turn
side-call hook, `append_system_note()`, effort per call. Module variable `edge_mode =
"cloudfront_default"`.

## Call handler (`pretexter/voice.py`)
One `PretexterCall` per phone call, plugged into the shared core's handler factory. Interface
agreed with the Awaab Line thread on 7 Dec (core v0.1.0, pending):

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
