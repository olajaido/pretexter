# infra

`modules/fargate-wss-service` and `modules/network` are vendored from awaab-line at relay_core
v0.1.0. Do not edit them here; change upstream and re-sync with awaab-line's
`scripts/export_vendored.sh <tag> <dest>`.

The module puts the service behind an internal ALB reached through a CloudFront VPC origin
(`edge_mode = "cloudfront_default"`), with WAF on the distribution and the origin secret in SSM.

`envs/demo` (week 4) will hold Pretexter's root module: remote state in S3 with locking, GitHub
OIDC role, plan in CI, apply behind a manual approval gate. Nothing is created until the owner
says go.
