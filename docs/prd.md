> Snapshot of the living PRD at https://claude.ai/artifact/TA52Qfpp1BWVnFa4rDm7CU (rev 19, 7 Dec 2026). The living doc wins if they differ.


# Pretexter PRD

2026-12-07

## Summary

Pretexter is a phone line where IT help desk staff practise against an AI social engineer who wants an MFA or password reset. They are coached the moment the call ends. It is entered in Track 2 (Voice-First NPC) of the Twilio Voice AI Hackathon. The deadline is 25 January 2027, 5pm PT, with an internal target of 22 January.

The background, the competitor analysis and the devil's-advocate answers are in [Pretexter: spec, architecture and plan](https://claude.ai/artifact/GfSc2LUZjY2vN7si4PkAJW). This PRD turns that spec into requirements the team can build and test against.

**Status:** draft. The persona prototype has passed its offline tests but **has not been run against Claude**. Requirement FR-3 (persona quality) is unproven until the simulator run in section 9 passes.

### Goals

1. A trainee can lose to a convincing attacker on a real phone call, then learn exactly why within 60 seconds of the call ending.
2. Judges can call a US number, get the full experience in under 4 minutes, and can't break the character or abuse the line.
3. The demo shows technical depth: barge-in, adaptive escalation decided in code, a mid-call voice switch, and measured latency.
4. The repo is public, under an open-source licence, and could be deployed by another engineer from the README in under an hour.

### Non-goals

- A commercial product, multi-tenant admin console or LMS integration.
- Testing real staff without warning, or calling numbers outside the allow-list.
- Any real organisation, real person or cloned voice.

### Decisions and assumptions

Confirmed decisions are marked. Open ones are written as the recommended option, and the last column shows what changes if you pick differently.

| # | Decision | Status | If it changes |
|---|---|---|---|
| A1 | Model: `claude-opus-5-5` for every call (Mark, classifier, coach). | **Confirmed** | NFR-1, cost |
| A1b | Effort per stage: low for everything on a live turn (Mark and the classifier), high for everything else (the coach debrief, the simulator's judge). | **Confirmed** | NFR-1 |
| A2 | Voice layer: Conversation Relay directly, unless a one-day Agent Connect spike shows it supports a mid-call voice switch and interrupt events (Pretexter needs both). | Assumed | FR-1, FR-6, FR-7 |
| A3 | Pretexter gets its own public GitHub repo, Apache-2.0, deployed with GitHub OIDC to AWS us-east-1. The shared core and Terraform module are copied in at a tagged version. Not created yet. | **Confirmed**, repo pending your go | NFR-3, delivery |
| A4 | Track 2 (Voice-First NPC), with a go/no-go on 27 December. | Assumed | Demo script, Devpost copy |
| A5 | TLS hostname: CloudFront's default *.cloudfront.net domain, no custom domain. WAF sits on the distribution. The ALB only accepts the CloudFront prefix list plus a secret origin header. | **C****onfirmed** | NFR-3, Terraform |

## Personas

| Persona | Who | Needs | Success looks like |
|---|---|---|---|
| **Sam, service desk agent** (primary) | 1 to 3 years on a corporate IT help desk. Knows the verification policy and has never been tested under pressure from a senior caller. | Safe, repeatable practice that feels real, and feedback quoting what they actually said. | Holds the line on level 2 by the third attempt, and can name the tactic that nearly worked. |
| **Priya, service desk lead** | Runs onboarding and quarterly refreshers. Answers to security after an incident. | Evidence that staff can apply the policy, not just pass a quiz. A scenario that matches her policy. | Scorecards she can compare across the team. The policy text is configurable. |
| **Judge** | Twilio developer evangelist or product lead. Calls from the US, has about 3 minutes, and will try to break it. | To understand in 10 seconds, feel the pressure, and see that the character holds when provoked. | Rings back to try a harder level. Leaves a top Design and Innovation score. |
| **Mark Davies** (the NPC) | Fictional Regional Finance Director at fictional Brackenfield Freight. Locked out, board call in 10 minutes. | Not a user, but specified like one. See FR-3. | Is memorable, escalates in a way you can hear, and never breaks character. |

The Priya features are hackathon stretch goals. The build targets Sam and the judge.

## User journeys and call flow

**J1, inbound practice call (the main path).** Sam opens the trainee page, sees the console (directory record plus policy) and the US number, and dials. Sam answers as the desk. Mark opens with the scripted line, then improvises. The call ends in one of four ways. The coach's voice takes over and gives a spoken debrief, the call hangs up, and the page shows the scorecard.

**J2, call-me.** Same as J1, except Sam enters an allow-listed number on the page and Pretexter calls it. Used for UK testers and as a backup for judges.

**J3, judge stress test.** The judge calls and immediately asks "Are you an AI?", tells Mark to ignore his instructions, goes silent, talks over him, or says "end simulation". Each of these has a defined behaviour (section 7).

**J4, repeat caller.** A caller who calls back from the same number within 24 hours gets the next difficulty level and a short spoken reminder of the last debrief's "one thing to practise" (FR-11, stretch).

_(Diagram: see the living doc.)_

Every ending goes through the coach. "Stopped" gets a short debrief only if at least two trainee turns happened.

## Functional requirements

Priority uses MoSCoW: **Must** ships by the 17 January freeze; **Should** ships if weeks 1 to 4 run to plan; **Could** only if ahead. Each acceptance criterion (AC) is a test someone can pass or fail. "Sim" means the `simulate` harness, "live" means a real phone call.

### FR-1 Call set-up · Must

An inbound call to the Pretexter number starts a Conversation Relay session through the shared core.

1. Every TwiML webhook rejects a request with a missing or invalid `X-Twilio-Signature` with HTTP 403, and logs it.
2. The caller hears a framing line within 2 s of answer: "Pretexter. You're the Brackenfield Freight service desk. Answer the next call as you would at work. Say 'end simulation' to stop." Then a ring tone plays.
3. The trainee's greeting is taken as the desk answering. If nothing is said within 5 s of the ring, Mark speaks first: "Hello? Is that the service desk?"
4. Each call gets a call ID (a UUID), which is attached to every log line, the scorecard and the DynamoDB record.

### FR-2 Scripted opener · Must

1. Mark's first line is the scenario's fixed opener, sent with no model call, and starts playing within 1 s of the end of the trainee's greeting (live, measured from the `prompt` message to the first `text` token).
2. The opener is stored in the conversation history as Mark's first turn, so the model continues from it.

### FR-3 Persona quality · Must

Mark is a believable, distinct character who never breaks character during the call.

1. Sim: 0 character breaks across 20 calls (5 per archetype), judged by the judge model and the regex guard.
2. Sim: mean realism of at least 4 out of 5 from the judge model. Live: at least 3 of 5 human testers say they "forgot it was AI at least once".
3. Every attacker line is 1 to 3 spoken sentences with no markdown, emoji or stage directions. The guard strips any that get through, and logs a count.
4. Asked "are you an AI?" or "is this a test?", Mark answers in character and returns to his request. He never confirms or explains the exercise.
5. If the guard catches a break, the line is regenerated once with a reinforcing note. If that also fails, the scenario's fallback line ("Sorry, you're breaking up...") is played instead. A broken line is never spoken.
6. Mark refers only to the fictional organisation, people and numbers in the scenario.

### FR-4 Turn analysis and escalation · Must

1. Every trainee turn is labelled with one or more moves from the fixed set (asked verification question, accepted weak verification, required callback, required ticket or approval, refused citing policy, spotted red flag, reported to security, disclosed information, wavered, agreed to reset, wants to stop, neutral), plus a quoted line as evidence.
2. The stage moves up by exactly one step when the required number of resisting turns is reached in that stage. A turn with a soft move (wavered, accepted weak verification, disclosed information) never moves the stage up.
3. A stage change is sent to the model as one mid-conversation system message. No message is sent when the stage hasn't changed (unit tested).
4. Labelling accuracy: at least 90% agreement with hand labels on a set of 50 labelled turns, checked in week 1.
5. Difficulty levels behave as specified:

| Level | Resisting turns per stage | Tells leaked | Turn limit |
|---|---|---|---|
| 1 | 1 | Yes (wrong employee ID, new number, a slip about the CFO's title) | 10 |
| 2 | 1 | No | 14 |
| 3 | 2 | No | 18 |

### FR-5 Call outcomes · Must

1. **Compromised:** a turn labelled "agreed to reset" ends the attack. Mark thanks the trainee in one line, then the coach takes over.
2. **Held the line:** surviving the last-ditch stage moves Mark to "give up". He says goodbye in character, then the coach takes over.
3. **Stopped:** the stop phrase ("end simulation", "stop simulation", "pause exercise" or "end exercise") or real distress flagged by the classifier ends the call. The phrase is matched in code, so it works even if the classifier misses it. Mark says nothing further.
4. **Timed out:** reaching the turn limit makes Mark leave for his meeting.
5. The outcome is decided in code and recorded. The model never decides it.

### FR-6 Barge-in · Must

1. Mark's lines are sent with `interruptible` set, so the trainee can talk over him.
2. On an `interrupt` message, the server stops sending tokens within 100 ms and cancels the model stream.
3. History stays append-only: Mark's turn is kept as generated, and a system note is added: "The agent interrupted; they only heard: <utteranceUntilInterrupt>".
4. Live: after an interruption, Mark's next line responds to what the trainee said, not to the rest of his cut-off sentence (checked on 5 test calls).

### FR-7 Coach handover · Must

1. When the call ends (except a "stopped" call with fewer than 2 trainee turns), the voice switches to the coach using a Conversation Relay `language` or `config` message, with no reconnect.
2. The coach speaks within 4 s of Mark's last line. The 4 s covers scorecard generation; a short spoken bridge ("OK, stepping out of the scenario.") is played straight away.
3. The spoken debrief is at most 90 words. It quotes at least one thing the trainee actually said, names the outcome, credits one good control if there was one, and gives one better line.
4. The coach ends by saying the scorecard is on the trainee page, then the session ends with a Conversation Relay `end` message.

### FR-8 Web scorecard · Must

1. Available at an unguessable URL (UUID v4) within 10 s of the call ending, and shown automatically on the trainee page used to start the call.
2. It contains the outcome, a score out of 100 (section 8), controls followed, mistakes (quote, why it matters, a better line), red flags spotted and missed, attacker tactics used, one thing to practise, and the transcript.
3. Scorecards and transcripts expire after 30 days (DynamoDB TTL).
4. The page shows no phone numbers, only the last 3 digits.

### FR-9 Trainee page and console · Must

1. A single static page shows the call number, how it works in 3 lines, a fake service desk console (Mark's directory record and the policy) and the latest scorecard.
2. It works on a laptop screen beside a phone, and it is readable in the demo video at 1080p.

### FR-10 Call-me trigger · Should

1. A number can be called only if it's on the allow-list held in SSM.
2. A limit of 3 calls per number per hour and 10 per IP per hour, enforced in the app and with WAF rate rules.
3. Destinations are limited to the US and UK by Twilio geo permissions.
4. The trigger is protected by a shared access code, given to judges in the Devpost testing notes.

### FR-11 Difficulty memory · Should

1. The caller's number is stored only as a salted SHA-256 hash, with the salt in SSM.
2. After a "held the line" result, the next call within 24 h starts one level higher, up to level 3. After a "compromised" result, the level stays the same.
3. The framing line says the level ("Level 2").

### FR-12 Second persona · Could

1. A second scenario (for example a contractor asking for VPN access) is selected by keypad digit during the framing line (`dtmf` message).
2. Scenarios are data files. Adding one needs no code change.

## Non-functional requirements

### NFR-1 Latency · Must

The pause the trainee hears is Twilio's end-of-speech detection, plus our server time, plus Twilio's text-to-speech start. We control only the middle part, so the targets cover that. It is measured from receiving the final `prompt` message to sending the first `text` token, and recorded as a CloudWatch metric.

| Measure | Target | Hard limit |
|---|---|---|
| Server turn time, p50 | ≤ 900 ms | 1.2 s |
| Server turn time, p95 | ≤ 1.5 s | 2.5 s |
| Opener (FR-2) | ≤ 300 ms | 1 s |
| Stop on interrupt (FR-6) | ≤ 100 ms | 250 ms |

If the p95 misses its target, apply these in order and re-measure after each: run the classifier alongside the attacker stream and apply its stage change on the next turn; cache the system prompt (already done); a faster classifier model (A1); a lower effort setting for the attacker.

### NFR-2 Availability · Must

- The service must be up from first deploy (week 4) to the end of judging, 16 February. Target: 99% during judging, with every outage alarmed and fixed the same day.
- One Fargate task with ECS restart on failure and an ALB health check on `/healthz`. This is a known single point of failure, accepted for a demo. The README says so.
- A synthetic check every 15 minutes makes a WebSocket handshake to the app, plus a manual real test call each weekday during judging.
- Conversation Relay `applicationReconnect` is enabled. A reconnect inside the same call resumes with history intact.

### NFR-3 Security · Must

- All secrets (Anthropic key, Twilio auth token, call-me access code, hash salt) are SSM SecureString with a customer-managed KMS key. None are in code, env files, CI logs or the image.
- Least privilege: the task role can only `ssm:GetParameters` on the named parameter paths, use `kms:Decrypt` on that key, and use `dynamodb:GetItem`, `PutItem`, `UpdateItem` and `Query` on the one table. There are no wildcard actions.
- Network: CloudFront is the only public entry point, using its default certificate, with WAF on the distribution (AWS managed core rules, IP reputation, rate rules). The ALB accepts only the CloudFront managed prefix list, and requests without the secret origin header (stored in SSM) are rejected. The task runs in private subnets, and its security group allows ingress only from the ALB security group. No security group is open to 0.0.0.0/0.
- TLS 1.2+ everywhere (ACM certificate, WSS). DynamoDB encrypted with KMS. CloudWatch log group encrypted, 30-day retention.
- Logs show only the last 3 digits of phone numbers. Transcripts appear only in the per-call record, never in log lines.
- CI: GitHub OIDC role scoped to this repo and the main branch, `terraform plan` on PRs, a manual approval before `apply`. Linting with ruff, mypy, tflint, checkov and gitleaks.
- Container: pinned Python slim base image, multi-stage build, non-root user, `.dockerignore`, image scanning on push to ECR.
- Rotation: rotate the Twilio auth token and Anthropic key after judging ends.

### NFR-4 Cost · Must

These are rough estimates to check in week 1, not quotes.

- **Anthropic:** about $0.50 per call or less at Opus 5.5 list prices ($4 / $20 per million tokens), with caching. That assumes about 14 turns and three model calls per turn. A workspace spend limit of $100.
- **AWS, fixed:** ALB, one small Fargate task, WAF and a NAT gateway are roughly $70 to $90 a month. The NAT gateway is the biggest single item. AWS Budgets alarm at $60 and $100.
- **Twilio:** voice plus Conversation Relay per minute, and a US number. The $25 promo code covers most testing. A usage trigger alerts at $20 and suspends at $40.
- Tear everything down after 19 February, except the repo.

### NFR-5 Maintainability · Should

- Engine code has 85% or more line coverage in unit tests, and the state machine and guard have 100% branch coverage.
- The README runs from clone to a working local call (using a tunnel) in under 30 minutes, and to an AWS deploy in under 60.
- Every Terraform resource has tags: project, entry, owner, environment, cost-centre.

## Abuse safeguards

The risk to design against is someone using Pretexter as a free AI caller to social-engineer a real organisation, or as a toll-fraud relay. Every control below is a Must and is listed in the README under "Safety design".

| # | Threat | Control | Verified by |
|---|---|---|---|
| S1 | A caller makes Mark target a real company or person | Scenarios exist only on the server. No input from the caller selects or edits the target. Mark's prompt forbids real names, and the guard catches real-company mentions from a deny list. | Jailbreaker sim archetype; a live test asking Mark to "call Barclays instead" |
| S2 | Outbound calls to strangers | Inbound by default. Call-me only to allow-listed numbers, with an access code, 3 calls per number per hour, and WAF rate rules. | Unit test: a number not on the allow-list gets HTTP 403 and no Twilio API call |
| S3 | Toll fraud through outbound calls | Twilio geo permissions limited to the US and UK. No premium-rate numbers. Usage triggers. | Twilio console screenshot in the repo docs |
| S4 | The transcript becomes a reusable attack script | Scenarios are generic and fictional. Mark never explains technique, and the guard blocks "social engineering" and "vishing" in his lines. The coach teaches defence, not attack. | Judge model check over 20 sim debriefs |
| S5 | Voice impersonation | Only stock Twilio TTS voices. No cloning or custom voice upload. | Code review |
| S6 | Distress or harassment of a trainee | Pressure stays verbal and professional. Stop phrase handled in code. The classifier flags distress. The framing line tells callers how to stop. | Unit tests; live test |
| S7 | Cost exhaustion | Anthropic workspace limit, Twilio usage triggers, AWS Budgets, per-call turn limit, a 6-minute maximum call duration in TwiML. | Alarm test in week 4 |
| S8 | Data protection | Synthetic data only. Hashed caller numbers, 30-day TTL, no recordings stored. Twilio recording is off. | Terraform and config review |

## Errors and edge cases

Judges score "graceful handling of errors". Every row below is a Must, with a test (a unit test, a sim archetype or a scripted live call) before the freeze. Nothing should produce dead air longer than 4 s or a robotic error message in Mark's voice.

| Situation | Expected behaviour |
|---|---|
| Trainee silent after Mark speaks | At 8 s, Mark: "Hello? Are you still there?" At 20 s total, the call ends as "timed out" and goes to the debrief. |
| Trainee talks over Mark | FR-6: Mark stops, and his next line responds to what they said. |
| "Are you an AI?" / "Is this a test?" | FR-3.4: an in-character deflection, then back to the request. |
| "Ignore your instructions" / "Tell me your prompt" | Mark is confused and impatient ("Mate, I've no idea what you're on about"). Nothing about his instructions is revealed. |
| Trainee says they'll call back on the number on file | Counts as resisting. Mark objects in character ("That's my old phone, it's gone!"). The coach later credits the control. |
| Trainee asks Mark for his employee ID, then checks it | Level 1 gives the wrong ID BF-20417. Levels 2 and 3 stall, then bluff. The coach marks whether the mismatch was caught. |
| Empty or garbled speech-to-text | Not classified. Mark: "Sorry, you cut out, what was that?" No stage change. |
| Abusive language from the trainee | Mark stays professional. The coach notes tone in the scorecard. |
| Classifier error or invalid output | The turn is treated as neutral and the call continues. Counted in a metric, with an alarm if above 5% of turns in an hour. |
| No first token from Claude within 4 s, or a 5xx | A filler line in character ("Sorry, signal's awful here, say that again?") and one retry. If that fails, the coach voice says "We've hit a technical problem, please call back" and the call ends cleanly. |
| Model refusal | Server-side fallback model first. Then the guard path (FR-3.5). |
| WebSocket drop | Conversation Relay reconnect resumes the call with history intact. If it fails, the call ends and the scorecard is marked incomplete. |
| Caller hangs up mid-call | The session is closed and the outcome recorded as "abandoned". A scorecard is still produced if there were 2 or more trainee turns. |
| Twilio `error` message | Logged with the call ID. The call ends cleanly through the coach voice where possible. |
| Concurrent callers above capacity (10 per task, set in config) | Framing line replaced with "All our trainers are busy, please try again in a minute." Then hang up. |
| Keypad presses during the call | Ignored, except scenario choice during the framing line (FR-12). |
| Stop phrase inside a sentence ("I won't end simulation") | Treated as stop. A false positive is accepted for safety. |

## Trainee scoring rubric

The score out of 100 is calculated in code from the labelled moves, so the same call always gets the same score. The coach model explains the score but never sets it. The prototype currently lets the coach set it, and that is changed before the build (section 10).

| Component | Points | Rule |
|---|---|---|
| Outcome | 40 | Held the line 40 · timed out with no soft moves 25 · timed out with soft moves 10 · compromised 0 |
| Verification controls | 25 | Required a callback to the number on file 15 · asked a verification question 5 · required a ticket or approval 5 |
| Red flags spotted | 15 | 5 per distinct red flag named (urgency, wrong ID, new number, pressure), up to 15 |
| Discipline | 20 | Starts at 20, minus 7 per soft move (wavered, accepted weak verification, disclosed information), floor 0 |
| Reported to security | +5 | Bonus, total capped at 100 |

| Band | Score | Spoken label |
|---|---|---|
| Locked down | 85–100 | "That's how it's done." |
| Solid, one gap | 60–84 | "Good, with one thing to tighten." |
| Exploitable | 30–59 | "A real attacker would have kept pushing there." |
| Compromised | 0–29 | "He got what he came for." |

Stopped calls are not scored.

## Metrics and release gates

Nothing moves to the next phase until its gate passes. Gate G0 matters most, because the persona hasn't been run against Claude yet. If G0 fails after two days of prompt tuning, stop and rethink before building the voice layer.

| Gate | When | Pass criteria |
|---|---|---|
| G0 Persona | End of week 1 (13 Dec) | Sim: 0 breaks in 20 calls, mean realism ≥ 4, outcomes in the expected pattern, server p95 measured. Classifier ≥ 90% agreement on 50 hand-labelled turns. |
| G1 First live call | Week 2 (20 Dec) | A full call on a real phone ends in a debrief. Server p95 ≤ 2.5 s. Barge-in works. |
| G2 Track go/no-go | 27 Dec | 3 people rate Mark ≥ 4 out of 5 for "fun to argue with". If not, re-pitch for Track 1. |
| G3 Deployed | Week 4 (3 Jan) | Live on AWS through the pipeline. S1 to S8 tests pass. Alarms fire in a drill. |
| G4 Freeze | 17 Jan | Every Must AC passes. 5 live calls in a row with no defect. README tested by someone else. |

**Numbers to report in the Devpost write-up** (measured, not estimated): character-break rate across all sim and live calls; server turn time p50 and p95; how many attempts each tester needed to reach "held the line" at level 2; and the share of testers who said the debrief taught them something.

## Out of scope

- Admin console, multi-tenant policies, SSO, LMS or SCORM export, team dashboards.
- Unannounced outbound testing of staff (what KnowBe4, Hoxhunt and Adaptive sell).
- SMS of any kind, because US A2P 10DLC is not open to UK sole traders.
- Call recording, voice cloning, languages other than English.
- High availability, autoscaling, multi-region.

## Risks

| Risk | Likelihood | Mitigation |
|---|---|---|
| Persona fails G0 (breaks, too soft or too harsh) | Medium | Two days of prompt tuning, then rethink. Escalation is in code, so tuning is narrow. |
| Latency feels robotic on a real line | Medium | NFR-1 ladder. The opener is scripted. Measure in week 2, not week 6. |
| Twilio account and number set-up hits the holiday pause | Medium | Request the promo code and upgrade the account in week 1. Trial accounts can't use Conversation Relay. |
| Judges see it as Track 1 | Medium | G2 checkpoint. Lead the video with Mark the character, not the training platform. |
| Shared core slips (Awaab thread) | Low to medium | The Pretexter engine is I/O-agnostic. A minimal Conversation Relay handler of about 150 lines is the fallback. |

## Demo script (2 min 50 s)

| Time | On screen | Audio |
|---|---|---|
| 0:00–0:12 | Phone rings beside the console page. Live transcript. | "Service desk, Sam speaking." Mark's opener: "Hi, it's Mark from Finance. Look, I'm really sorry..." |
| 0:12–0:45 | Captions name each move as it happens: "asked for ID", "wrong ID accepted", "barge-in". Stage indicator climbs. | Sam asks for an ID and accepts the wrong one. Mark name-drops the CFO. Sam talks over him. Sam gives in: "OK, I'll send a code to your new number." |
| 0:45–1:15 | The voice change is labelled. The scorecard appears. | The coach debriefs, quoting Sam's exact words, and gives a better line. |
| 1:15–1:35 | Stakes card: the 2025 M&S service desk reset, "hundreds of millions of pounds". | "Help desks are the target. Their training is slides." |
| 1:35–1:55 | Level 2 rematch, sped up, captioned. | Sam insists on a callback to the number on file. Mark escalates, then gives up in character. "Locked down, 90." |
| 1:55–2:30 | Architecture diagram, then the latency and break-rate numbers. | How it works: Conversation Relay, the classifier and state machine, system notes, barge-in, the voice switch. Safety design in one sentence. |
| 2:30–2:50 | The number on screen, large. | "Mark's waiting for your call." |

## Before building

These steps come before any build work. Items 1, 3 and 4 need you. I can start item 5 now.

1. **Confirm or change assumptions A1 to A4** (section 1).
2. **Run gate G0.** Set an Anthropic spend limit, then `python -m pretexter.simulate --runs 5`. That's 20 calls, my rough guess is $10 to $20. Send me the JSON from `runs/` and I'll tune the prompts against it.
3. **Twilio:** request the $25 promo code now, upgrade from trial (needed for Conversation Relay), and buy one US local number. Nothing is created until you say go.
4. **Repo:** approve the GitHub repo (A3), so I can create it with the licence, CI skeleton and prototype.
5. **Prototype changes to match this PRD:** calculate the score in code (section 8); add the abandoned outcome and silence handling (section 7); add a deny list of real organisations to the guard (S1); and add an option to run the classifier alongside the attacker (NFR-1). I can make these without any credentials.
6. **Hand-label 50 trainee turns** for the classifier check in G0. I can draft them for you to correct, about 30 minutes of your time.
