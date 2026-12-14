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

Needs Terraform **exactly 1.14.2** (see Supply chain pins below), AWS CLI v2, and admin access to the account
(`aws sso login --profile <p>; export AWS_PROFILE=<p>`).

**1. Bootstrap**

```bash
cd infra/bootstrap
terraform version         # must say v1.14.2
terraform init -lockfile=readonly   # never -upgrade
terraform apply -var owner=<your-handle>
# If awaab-line's bootstrap already created the GitHub OIDC provider in this account, add:
#   -var create_github_oidc_provider=false
terraform output        # note the four values
```

The CI roles trust the repo's OIDC `sub` claim prefix (`github_oidc_sub_prefix`). This repo
uses GitHub's immutable subjects, so the prefix carries numeric IDs:
`repo:olajaido@102736714/pretexter@1487195671`. For a fork or another repo, read yours with
`gh api repos/<owner>/<repo>/actions/oidc/customization/sub` (field `sub_claim_prefix`) and pass
`-var github_oidc_sub_prefix=...`. A mismatch shows up in CI as "Not authorized to perform
sts:AssumeRoleWithWebIdentity"; CloudTrail's failed `AssumeRoleWithWebIdentity` events show the
`sub` GitHub actually sent (`userIdentity.userName`).

Keep `infra/bootstrap/terraform.tfstate` safe. It is gitignored, and it only describes the
bucket and roles, with no secrets. The lock files are already committed; if `init` wants to
change one, stop and ask (see below).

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

## Supply chain pins (HCSEC-2026-64)

HashiCorp disclosed a CI breach in December 2026 (HCSEC-2026-64). The intrusion began on 5 Dec 2026
and the attackers took release-signing keys and registry credentials. `terraform-provider-aws`
is on the affected-repository list. No malicious release has been found, and key rotation is
not yet confirmed. HashiCorp's advice is to use only releases published before 5 Dec 2026, pin
exact versions, commit lock files, and avoid `-upgrade` until rotation is done.

What this repo pins, and when each artefact was published (Last-Modified on releases.hashicorp.com):

| Artefact | Pin | Published |
|---|---|---|
| Terraform CLI | `= 1.14.2` (`required_version`, CI `TF_VERSION`) | 11 Dec 2025 |
| hashicorp/aws | `= 6.75.0` | 3 Dec 2026 |
| hashicorp/random | `= 3.9.1` | 11 Sep 2026 |
| hashicorp/setup-terraform action | commit `b9cd54a` (v3) | 19 Aug 2024 |

- `.terraform.lock.hcl` is committed in `infra/bootstrap` and `infra/envs/demo`. It holds `h1:`
  hashes for linux_amd64, darwin_arm64 and darwin_amd64 (computed from zips checked against the
  release `SHA256SUMS`) plus `zh:` hashes for every platform. `init` fails if a download does not
  match.
- CI runs `terraform init -lockfile=readonly`, so a run can never rewrite the lock.
- All GitHub Actions in `deploy.yml` are pinned to commit SHAs, not moving tags.
- The vendored modules allow `>= 6.0, < 7.0`; the root's exact pin wins.
- Do not add Dependabot or Renovate for Terraform until HashiCorp confirms the new signing key.
  To upgrade later: pick a release published after rotation, check its `SHA256SUMS` signature
  against the new key, run `terraform providers lock -platform=linux_amd64 -platform=darwin_arm64
  -platform=darwin_amd64`, and review the lock diff in a PR.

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
