# Attacker's-eye dashboard (upgrade B)

A live web view of a practice call, from the attacker's side. It's built for the demo video and
for a trainer watching a trainee:

- **Ladder:** where the attacker is on the escalation ladder (rapport, urgency, authority,
  frustration, last ditch, give up). Code moves it, not the model.
- **Transcript:** each line as it's spoken, with the classifier's move labels on each trainee
  turn (green resists, amber soft, red lost) and the wait time on each attacker line.
- **Pretext and goal:** what the caller is pretending and what they want, taken from the scenario
  pack.
- **Dossier (campaign call 2):** the facts leaked on call 1 that passed `campaign.verify_facts`.
- **Flagged disclosures:** turns labelled `disclosed_information`, quoting the analyst's evidence.
- **Controls:** every check in the cited scoring policy, ticked when its move appears. Discipline
  turns amber on the first soft move.
- **Score:** the code-computed score and band once the written debrief finishes, plus the coach's
  headline and the one thing to practise.
- **Attack path:** after call 1, the verified facts that will arm call 2. After call 2, which of
  them the attacker used and whether they worked.

The dashboard shows only data that code decided or that the call itself produced. Nothing is
generated for display.

## Open it

```bash
URL=$(cd infra/envs/demo && terraform output -raw dashboard_url)   # or https://<id>.cloudfront.net/dashboard
KEY=$(aws ssm get-parameter --name /pretexter-demo/dashboard-token --with-decryption \
      --query Parameter.Value --output text)
open "$URL?key=$KEY"
```

Opening that link swaps the key for an HttpOnly, Secure, SameSite=Strict cookie (12 hours,
scoped to `/dashboard`) and redirects, so the key leaves the address bar. The newest live call
opens automatically.

Locally: `PRETEXTER_DASHBOARD_TOKEN=$(openssl rand -hex 20) uvicorn --factory pretexter.server:create`,
then open `http://localhost:8080/dashboard?key=...`.

## "Call me" button

A select and a **Call me** button in the header make Pretexter ring an allow-listed phone, so a
judge or tester outside the US (who cannot dial the toll-free number) can take a call. It is
off unless the four parameters below exist and the repo variable `CALL_ME_ENABLED` is `true`.

Set it up once (the owner, from a shell; values are read without echo and never committed):

```bash
P=/pretexter-demo
read -rs SID;  aws ssm put-parameter --type SecureString --name $P/twilio-account-sid    --value "$SID"
read -rs KEY;  aws ssm put-parameter --type SecureString --name $P/twilio-api-key-sid    --value "$KEY"
read -rs SEC;  aws ssm put-parameter --type SecureString --name $P/twilio-api-key-secret --value "$SEC"
read -rs NUMS; aws ssm put-parameter --type SecureString --name $P/call-allowlist        --value "$NUMS"
unset SID KEY SEC NUMS
```

- Use a Twilio **API key** (Console, Account, API keys; Standard), not the auth token, so it can
  be revoked on its own. Rotate it by creating a new key, updating the parameter, forcing a new
  deployment, then deleting the old key.
- `call-allowlist` is comma-separated E.164 numbers, e.g. `+447700900123,+15555550100`.
- Then set the repo variable `CALL_ME_ENABLED=true` and re-run the deploy.

Guards:
- Only signed-in dashboard viewers see it. The page gets masked numbers (`*********123`) and
  posts an index, so no phone number reaches the browser or can be typed in.
- One call per 60 s and 10 per rolling hour, across all viewers (`CallLimiter`), plus the
  600 s call time limit and Twilio geo permissions (UK and US only).
- POST needs `Content-Type: application/json` and, when the browser sends it,
  `Sec-Fetch-Site: same-origin`, on top of the SameSite=Strict cookie.
- Twilio errors are logged server-side with the number masked; the page only sees
  "Twilio said no".

The call itself is an ordinary outbound practice call (`pretexter/call_me.py`): Twilio fetches
`/twiml`, the trainee hears the scenario menu, and the call shows up on the dashboard.

## Design and limits

- **Off by default.** Without `PRETEXTER_DASHBOARD_TOKEN` (24 or more characters), every
  `/dashboard` path returns 404 and calls publish nothing.
- **In memory, one process.** The newest 20 calls are kept for one hour, then dropped. Nothing
  is written to disk or DynamoDB. This fits the demo stack, which runs one Fargate task and one
  uvicorn worker. With more than one task, a viewer could land on a task that doesn't hold the
  call. Scaling out would need a shared bus (DynamoDB Streams or ElastiCache) plus sticky
  sessions. That's a single point of failure accepted for the demo.
- **Server-sent events** carry `id` fields, so a dropped connection resumes from
  `Last-Event-ID`. A 15-second heartbeat keeps the stream inside CloudFront's 60-second origin
  read timeout.
- **A slow viewer never slows a call.** Each viewer has a bounded queue. A viewer that falls
  behind is disconnected and reconnects with a replay.
- **Security:**
  - CSP `default-src 'none'`, with scripts and styles from self only.
  - Call text is rendered with `textContent`, never as HTML.
  - Responses are `no-store`.
  - Requests need the CloudFront origin header when `ORIGIN_VERIFY_SECRET` is set.
  - WAF rate limits apply as for every other path.
- **Rotating the key:** `terraform apply -replace=random_password.dashboard_token`, then
  redeploy so the task reads the new value. Rotating logs everyone out.
