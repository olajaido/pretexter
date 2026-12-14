# Adaptive trainee memory and team view (upgrade C)

Pretexter remembers how each trainee did and aims their next call at their weak spot. A
trainer gets a team page that shows progress.

## Identity without sign-in

There is no sign-in (D8), so the phone number stands in for the trainee:

- Inbound calls use the number that rang in. Outbound calls (`call_me`, or a future "Call me"
  button) use the number we rang.
- We store `HMAC-SHA256(number, PRETEXTER_TRAINEE_SALT)`, cut to 20 hex characters. The number
  itself is never written anywhere.
- In AWS, Terraform generates the salt into the SSM SecureString `/pretexter-demo/trainee-salt`.
  Without a salt the feature is off.
- Rotating the salt (`terraform apply -replace=random_password.trainee_salt`) starts everyone
  fresh.
- Limit: two people sharing one phone count as one trainee. Proper identity comes with sign-in
  after the hackathon.

## What is remembered

For each scored call, built in code by `memory.summarise`:
- the scenario, role, difficulty, outcome, score and band;
- the ladder stage the attacker was in each time the trainee gave ground (a soft move), and the
  stage where they were compromised;
- the policy controls they missed (checks worth points that weren't met);
- what the call was aimed at, and whether they held when that pressure came.

There's no transcript and no model text. Profiles keep the last 20 calls and expire 180 days
after the last one (DynamoDB TTL). Unscored calls (stopped, or hung up early) are not recorded.

## How the next call adapts (`memory.plan_next`, rules in code)

- **Focus tactic:** the stage they gave ground in most over their last five calls. A compromise
  counts double, and ties go to the most recent.
- **Difficulty:**
  - two strong holds in a row (held the line, 80 or more) step it up by one, to a maximum of 3;
  - two compromises in a row step it down by one;
  - otherwise it stays the same.
  - A `difficulty` parameter on the call still wins.
- **Attacker:** gets one fixed sentence built from the stage enum ("On earlier practice calls
  this person gave ground when you used urgency and time pressure. Bring that in early…").
  Stored data never reaches the prompt as free text, in line with the packs-are-data rule.
- **Trainee:** hears "Welcome back. Last time, urgency and time pressure got the better of you.
  This call will test that." before the menu.
- **Coach:** gets the trend: earlier calls, the focus, whether they held under it this time, and
  the score change.
- **Dashboard:** the live view shows "Aimed at this trainee's weak spot".

## Team view

`/dashboard/team` is behind the same key as the dashboard. It lists each pseudonymous trainee
with:
- their number of calls and when they last called;
- their last outcome;
- a trend of their last 10 scores;
- their current weak spot, which is the next focus;
- the control they miss most often.

It reads one DynamoDB item, the roster, which is updated after each call. There are no table
scans.

## Storage

Memory shares the campaigns table: the partition key `code` holds `trainee#<id>` for each
profile and `roster#trainees` for the roster. The task role already has GetItem and PutItem on
that table, so no IAM change is needed. Locally it uses `runs/trainees/` instead (or
`PRETEXTER_TRAINEE_DIR`).
