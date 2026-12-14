# infra

`modules/fargate-wss-service` and `modules/network` are vendored from awaab-line at relay_core
v0.1.2. Do not edit them here; change upstream and re-sync with awaab-line's
`scripts/export_vendored.sh <tag> <dest>`.

The module puts the service behind an internal ALB reached through a CloudFront VPC origin
(`edge_mode = "cloudfront_default"`), with WAF on the distribution and the origin secret in SSM.

`bootstrap/` (run once by the owner) creates the KMS-encrypted state bucket and the GitHub OIDC
plan and apply roles. `envs/demo/` is Pretexter's root module: native S3 locking, DynamoDB
campaign store, SNS alarms, the service. CI plans on every PR and applies on `main` only after
the owner approves the `demo` environment. Runbook and costs: docs/deploy.md.
