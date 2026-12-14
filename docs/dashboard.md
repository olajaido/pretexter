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
