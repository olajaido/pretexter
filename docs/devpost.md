# Devpost submission text

Copy each section into the matching Devpost field. The dashboard key goes only in the
private "testing instructions" field, never in this repo.

## Name
Pretexter

## Tagline (under 200 characters)
An AI social engineer rings your IT help desk. Practise holding the line, get a debrief
scored against real verification policy, and watch the attack from the attacker's side.

## Track
Track 2, Voice-First NPC.

## Inspiration
Recent breaches did not start with malware. They started with a phone call to the IT help
desk: someone sounding stressed and senior asks for an MFA reset, and gets it. CISA's
advisory AA23-320A describes exactly this. Help desk staff are trained with slides and a
quiz, then tested for the first time by a real attacker. We wanted a practice line where
the first attacker you meet is a safe one.

## What it does
- You ring a number, pick a scenario, and an AI caller tries to get a password reset, a
  new MFA device or a one-time code. Five scenarios, including one where you are the
  employee and the caller pretends to be IT.
- Code drives the pressure up a ladder (rapport, urgency, authority, frustration, last
  ditch, give up). Claude plays the caller and never breaks character.
- Verify the caller properly: say you will ring back on the number on file, or press 9.
  The genuine colleague answers in a different voice and has no idea what you mean.
  Ring the number the caller gave you, and the attacker picks up.
- Kill chain: on call 1, fake IT fishes for your details. On call 2, the attacker rings
  the help desk as you, using only what you actually leaked.
- The moment the call ends, a coach speaks the debrief. The score is computed in code from
  a policy file where every check cites NIST SP 800-63B-4, CISA or NCSC.
- A live attacker's-eye dashboard shows the ladder, the move behind each line, the
  dossier, and the checks ticking. A team page shows who is weak where.
- Pretexter remembers which tactic gets each trainee (by a salted hash of their number)
  and aims the next call at it.

## How we built it
- Twilio Conversation Relay over WebSocket: streamed text tokens, barge-in interrupts,
  DTMF, mid-call voice switching for the coach and the genuine colleague, turn detection,
  `end` with handoff data. TwiML `<Connect>` with custom parameters, signature validation,
  and the REST API for outbound practice calls.
- Claude: the caller runs on Sonnet 5.5 with thinking off for speed. Opus 5.5 classifies
  each trainee turn in parallel (low effort), verifies leaks, and writes the debrief (high
  effort).
- Python 3.12 and FastAPI on ECS Fargate (ARM64) in private subnets, behind an internal
  ALB reached only through a CloudFront VPC origin with WAF. DynamoDB with TTL, SSM
  SecureString for every secret, CloudWatch alarms.
- Terraform with exact provider pins and committed lock files, GitHub Actions with OIDC:
  plan on every PR, apply behind a manual approval.
- An offline simulation harness: Claude plays four trainee archetypes against every
  scenario, and an Opus judge rates realism and character breaks.

## Challenges we ran into
- Latency. Opus with forced thinking gave a 2.9 s p95 wait. A measured A/B moved the
  caller to Sonnet 5.5, the classifier to run in parallel, and clause-by-clause streaming
  with a short filler. Live calls now wait 1.1 to 1.6 s.
- Keeping the caller in character when judges try to break it. A regex guard checks every
  clause, the caller never claims to be human, and a jailbreak in simulation led to a
  guard fix.
- Phone speech arrives in fragments, so "I can do that... what happens to your old
  authenticator?" first looked like giving in. The outcome logic now needs a completed
  action.
- Making sure a model cannot invent a leak. Code keeps a fact only if it appears in the
  trainee's own words.
- CloudFront VPC origins with WebSockets: the ALB security group needs CloudFront's
  origin-facing prefix list, not the VPC CIDR.

## Accomplishments that we're proud of
- A real callback with a real twist: the genuine colleague, a different voice, mid-call.
- A two-call kill chain where call 2 is built from what you actually said on call 1.
- A score you can defend: every point cites a published standard, and code computes it.
- 59 of 60 simulated calls stayed in character.

## What we learned
- Let code own decisions (stage, outcome, score, callbacks) and let the model own the
  voice. It is easier to test and much harder to jailbreak.
- Measure latency where the trainee feels it, from end of speech to first audio.

## What's next for Pretexter
- Sign-in, organisation policies and scenario upload, so a service desk lead can run it for
  their own team.
- More attack patterns: SIM swap, vendor impersonation, deepfaked executive voice.
- Scheduled surprise calls, with consent, to measure real-world readiness.

## Built with
twilio, conversation-relay, claude, anthropic, python, fastapi, aws, ecs-fargate,
cloudfront, dynamodb, terraform, github-actions

## Testing instructions (private field)
- Call +1 877 306 2981 and choose a scenario on the keypad. Say "end simulation" to stop.
- To try the kill chain: choose the campaign option, finish call 1, note the six-digit
  code, call again and choose "continue a campaign". Press 9 at any time on call 2.
- Dashboard: `https://d2zt5s3eusf3o7.cloudfront.net/dashboard?key=<KEY>` (paste the key here
  when submitting, not in the repo). Open it before you call; it follows the newest call.
- Outside the US: tell us your number and we will add it to the allow-list, then press
  "Call me" on the dashboard and Pretexter rings you.
