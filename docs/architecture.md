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
