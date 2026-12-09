# Plan to 25 January 2027

Submit target Friday 22 Jan. Hard deadline Monday 25 Jan 5pm PT (1am UK, Tue 26 Jan).
Feature freeze Sunday 17 Jan. Keep it running through judging, 4 to 16 Feb.

| Week | Goal | Done when | Gate |
|---|---|---|---|
| 1 · 7–13 Dec | Prove the persona: run `simulate`, tune prompts and difficulty. Request the Twilio $25 promo code (fulfilment pauses 23 Dec–4 Jan). Repo, CI, context docs. Agent Connect one-day spike. | 8/8 calls in character, expected outcomes per archetype, attacker first-token p95 measured | G0 |
| 2 · 14–20 Dec | First real phone call: engine on the vendored shared core, run locally through a tunnel. Barge-in and scripted opener working. | You can lose to Mark on a real phone | G1 |
| 3 · 21–27 Dec | Coach voice switch, spoken debrief, web scorecard, DynamoDB. Lighter week. Track checkpoint: is Mark fun? | Full call ends in a spoken debrief and a scorecard link | G2 |
| 4 · 28 Dec–3 Jan | Deploy to AWS via pipeline (plan → manual gate → apply). Abuse controls: allow-list, WAF rate limits, geo permissions, spend caps. | Live on a US number, alarms green | G3 |
| 5 · 4–10 Jan | Test with 3–5 real help desk/IT people; tune. Per-trainee difficulty memory. Second persona only if ahead. | Testers say the debrief taught them something | |
| 6 · 11–17 Jan | Harden: silence, STT errors, reconnects. README, architecture write-up, video script. | Feature freeze 17 Jan | G4 |
| 7 · 18–24 Jan | Record video (<3 min, live call in first 10 s), Devpost text, test judge number from the US, submit. | Submitted 22 Jan | |

Biggest schedule risks: Twilio account/number set-up over the holiday pause, and latency on a
real line. Both are front-loaded into weeks 1 and 2.

## Week 1 checklist
- [x] Text prototype, 30 offline tests
- [x] PRD, decisions log, CLAUDE.md in repo
- [x] G0 simulate runs 1–4 (docs/g0-results.md): persona pass; Mark on Sonnet 5.5 (A1c)
- [ ] Twilio promo code requested; account upgraded (trials lack Conversation Relay); US number
- [ ] Agent Connect spike: mid-call voice switch + interrupt events? Record result as A2
- [ ] Hand-label 50 classifier turns for a small eval set

## Week 2 progress (started early, 7 Dec)
- [x] Call handler with filler, barge-in, silence, stop phrase, coach hand-over; 8 offline tests
- [x] Vendor shared core v0.1.0; wire handler factory (`pretexter/server.py`); end-to-end WebSocket tests
- [x] Local run through a tunnel with a real Twilio number
- [x] First real call; call 3 ran end to end with the spoken coach (7 Dec)
- [x] Cited scoring policy (D7)
- [x] Five scenarios as validated JSON packs, keypad menu, role-reversed employee scenario (D8)
- [x] Upgrade A built: kill chain campaigns + real callback (D9, docs/kill-chain.md)
- [ ] Upgrade A: campaign sim run and a live two-call test
- [ ] G0 sim gate for each new scenario (`simulate --scenario <key> --runs 5`, user's key)
