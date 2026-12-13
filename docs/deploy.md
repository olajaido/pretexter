# Deploying Pretexter to AWS (demo)

Status: code ready, nothing created. Every step that creates a resource or spends money is
run or approved by the account owner.

## What gets created

```
Twilio ──HTTPS/WSS──> CloudFront (*.cloudfront.net, WAF) ──VPC origin──> internal ALB
                                                                          │ (private subnets)
                                                         ECS Fargate task (ARM64, 0.5 vCPU, 1 GB)
                                                           │ NAT ──> Anthropic API, Twilio API
                                                           ├──> DynamoDB pretexter-demo-campaigns (TTL)
                                                           ├──> SSM SecureString: API key, auth token
                                                           └──> CloudWatch logs + alarms ──> SNS email
```

- `infra/bootstrap`, run once by you: creates the encrypted state bucket (KMS, versioned, TLS
  only, native S3 locking) and two GitHub OIDC roles. `pretexter-gha-plan` is read-only.
  `pretexter-gha-apply` can only be assumed from the `demo` GitHub environment.
- `infra/envs/demo`, applied by CI after your approval:
  - the network: 2 AZs, 1 NAT gateway, flow logs;
  - the service module (vendored from awaab-line);
  - the campaigns table: PITR on, deletion protection on, 7-day TTL;
  - an SNS topic for alarms.
- Secrets never enter Terraform or its state. You put them into SSM yourself. The task
  reads them at start-up.

## Cost (us-east-1, estimate)

| Item | Per month |
|---|---|
| NAT gateway (1) + data | ~$33 |
| ALB (internal) | ~$18 |
| Fargate ARM64 0.5 vCPU / 1 GB, always on | ~$15 |
| CloudFront + WAF (web ACL, 4 rule groups) + logs | ~$10–15 |
| DynamoDB on demand, SSM, SNS | < $1 |
| **Total** | **~$75–80** |

Model calls are billed by Anthropic as today. Setting `desired_count = 0` stops only the
Fargate line. NAT and ALB keep billing until `terraform destroy`.

## One-time setup (you)

Needs Terraform 1.10 or later, AWS CLI v2, and admin access to the account
(`aws sso login --profile <p>; export AWS_PROFILE=<p>`).

**1. Bootstrap**

```bash
cd infra/bootstrap
terraform init
terraform apply -var owner=<your-handle>
# If awaab-line's bootstrap already created the GitHub OIDC provider in this account, add:
#   -var create_github_oidc_provider=false
terraform output        # note the four values
```

Keep `infra/bootstrap/terraform.tfstate` safe. It is gitignored, and it only describes the
bucket and roles, with no secrets. Commit `infra/bootstrap/.terraform.lock.hcl`.

**2. Secrets into SSM.** Nothing is echoed, nothing goes to shell history, and the value never
appears in the process list.

```bash
read -s ANTHROPIC_KEY
printf %s "$ANTHROPIC_KEY" | aws ssm put-parameter --region us-east-1 \
  --name /pretexter-demo/anthropic-api-key --type SecureString --value file:///dev/stdin
unset ANTHROPIC_KEY

read -s TWILIO_TOKEN
printf %s "$TWILIO_TOKEN" | aws ssm put-parameter --region us-east-1 \
  --name /pretexter-demo/twilio-auth-token --type SecureString --value file:///dev/stdin
unset TWILIO_TOKEN
```

Create the Anthropic key in the Claude Console. Servers cannot use `ant auth login`. To
rotate, re-run with `--overwrite`, then force a new deployment (`aws ecs update-service
--force-new-deployment ...`).

**3. GitHub settings** (repo → Settings), or ask Claude to set them through the API:

- Environments → New environment **`demo`**: required reviewer is you, and deployment
  branches are `main` only.
- Secrets and variables → Actions → **Variables**:
  - `AWS_PLAN_ROLE_ARN`, `AWS_APPLY_ROLE_ARN`, `TF_STATE_BUCKET`, `TF_STATE_KMS_KEY_ARN`:
    from the bootstrap output.
  - `OWNER`: your handle.
- Secrets and variables → Actions → **Secrets**: `ALARM_EMAIL`.

## Deploying (CI)

1. A pull request touching infra or app code runs **plan** (read-only role). The plan is in
   the job summary.
2. A merge to `main` runs plan again, then **deploy** waits for your approval on the `demo`
   environment. Approving it:
   - creates the image repository on the first run;
   - builds and pushes `linux/arm64`, tagged with the git SHA (tags are immutable);
   - applies, waits for the service to be stable, and smoke-tests `/healthz` through CloudFront.
3. The first apply takes about 15 minutes, mostly CloudFront. The job summary prints the
   webhook URL.

## After the first deploy (you)

- Twilio Console → your number → Voice configuration → "A call comes in": Webhook,
  `https://<id>.cloudfront.net/twiml`, HTTP POST.
- For outbound calls, `python -m pretexter.call_me` with `PUBLIC_BASE_URL=https://<id>.cloudfront.net`.
- Confirm the SNS subscription email so alarms reach you.

## Security notes

- There is no public ALB. Only CloudFront reaches it, through a VPC origin. The app also
  checks the secret origin header and Twilio's request signature.
- The task has no public IP. It reaches the internet through the NAT only.
- Task role: `GetItem` and `PutItem` on the campaigns table, nothing else.
- Apply role:
  - **Name-scoped to `pretexter-demo*`:** IAM roles, SSM parameters, DynamoDB, SNS, ECR and
    log groups.
  - **Not name-scoped:** EC2, ELB, ECS and CloudWatch (limited to us-east-1), and CloudFront
    and WAF. AWS cannot name-scope these when creating them.
  - **Why that is acceptable:** only the approved `demo` environment can assume the role. It
    is the main residual risk; tighten it after the hackathon with permission boundaries or
    a dedicated account.
- Suggested penetration-test scope:
  - WAF bypass on `/twiml` and `/relay`;
  - forged Twilio signatures;
  - campaign code brute force (6 digits, single use, 7-day TTL; WAF rate limit 600 per
    5 minutes per IP);
  - prompt injection through speech into the leak extractor (`verify_facts` filters it).

## Teardown

The campaigns table has deletion protection on. Turn it off first by setting
`deletion_protection_enabled = false` and applying. Then run `terraform destroy` in
`infra/envs/demo`. The state bucket has `prevent_destroy` set, so remove it last, by hand.
