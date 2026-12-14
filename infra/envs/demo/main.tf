# Pretexter demo environment (us-east-1). Applied only by CI's apply job in the "demo"
# GitHub environment (owner approval), or by the owner locally. See docs/deploy.md.
terraform {
  required_version = "= 1.14.2"
  required_providers {
    aws    = { source = "hashicorp/aws", version = "= 6.75.0" }
    random = { source = "hashicorp/random", version = "= 3.9.1" }
  }
  # Native S3 locking (no DynamoDB lock table). Bucket and KMS key come from backend.hcl:
  #   terraform init -backend-config=backend.hcl
  backend "s3" {
    key          = "pretexter/demo/terraform.tfstate"
    region       = "us-east-1"
    encrypt      = true
    use_lockfile = true
  }
}

provider "aws" {
  region = "us-east-1"
  default_tags {
    tags = {
      Project     = "pretexter"
      Environment = "demo"
      Owner       = var.owner
      ManagedBy   = "terraform"
      CostCentre  = "hackathon"
    }
  }
}

variable "owner" {
  description = "Tag value for Owner."
  type        = string
}

variable "image_tag" {
  description = "Immutable image tag (the git SHA CI built). Never latest."
  type        = string
}

variable "alarm_email" {
  description = "Where alarms go. Confirm the SNS subscription email after the first apply."
  type        = string
  sensitive   = true
}

variable "call_me_enabled" {
  description = "Dashboard 'Call me' button. Needs the four call-me SSM parameters (docs/dashboard.md) to exist first."
  type        = bool
  default     = false
}

variable "from_number" {
  description = "Twilio number outbound practice calls come from (E.164). Public: it is the demo line."
  type        = string
  default     = "+18773062981"
  validation {
    condition     = can(regex("^\\+[1-9][0-9]{7,14}$", var.from_number))
    error_message = "from_number must be E.164, e.g. +18773062981."
  }
}

variable "desired_count" {
  description = "Running tasks. Set 0 to pause the service (and its Fargate cost) between demos."
  type        = number
  default     = 1
}

data "aws_caller_identity" "current" {}
data "aws_partition" "current" {}
data "aws_region" "current" {}

locals {
  name = "pretexter-demo"

  # Built from plan-time values, not aws_dynamodb_table.campaigns.arn, so the task policy JSON is
  # known at plan. The vendored service module uses it in a count, which must be known at plan.
  campaigns_table     = "${local.name}-campaigns"
  campaigns_table_arn = "arn:${data.aws_partition.current.partition}:dynamodb:${data.aws_region.current.region}:${data.aws_caller_identity.current.account_id}:table/${local.campaigns_table}"
}

module "network" {
  source = "../../modules/network"
  name   = local.name
}

# ---- alarms ---------------------------------------------------------------------------------

resource "aws_sns_topic" "alarms" {
  name              = "${local.name}-alarms"
  kms_master_key_id = "alias/aws/sns"
}

resource "aws_sns_topic_subscription" "email" {
  topic_arn = aws_sns_topic.alarms.arn
  protocol  = "email"
  endpoint  = var.alarm_email
}

# ---- campaign store -------------------------------------------------------------------------

resource "aws_dynamodb_table" "campaigns" {
  #checkov:skip=CKV_AWS_119:AWS-owned key is enough for fictional training transcripts; switch to a CMK for real customer data
  name         = local.campaigns_table
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "code"

  attribute {
    name = "code"
    type = "S"
  }

  ttl {
    attribute_name = "expires_at"
    enabled        = true
  }

  point_in_time_recovery {
    enabled = true
  }

  server_side_encryption {
    enabled = true
  }

  deletion_protection_enabled = true
}

data "aws_iam_policy_document" "task" {
  statement {
    sid       = "Campaigns"
    actions   = ["dynamodb:GetItem", "dynamodb:PutItem"]
    resources = [local.campaigns_table_arn]
  }
}

# ---- secrets: created by the owner, never in Terraform or state -----------------------------
#   docs/deploy.md: aws ssm put-parameter --type SecureString --name /pretexter-demo/...
# Upgrade B: the dashboard key. Generated here (only CI and the owner can read state, which is
# KMS-encrypted) so there is no manual step; read it with
#   aws ssm get-parameter --name /pretexter-demo/dashboard-token --with-decryption
resource "random_password" "dashboard_token" {
  length  = 40
  special = false
}

resource "aws_ssm_parameter" "dashboard_token" {
  name        = "/${local.name}/dashboard-token"
  description = "Key for /dashboard?key=... (attacker's-eye view). Rotate: taint random_password."
  type        = "SecureString"
  value       = random_password.dashboard_token.result
}

# Upgrade C: trainees are identified by HMAC(phone number, this salt); the number is never
# stored. Rotating the salt (taint) starts every trainee's history afresh.
resource "random_password" "trainee_salt" {
  length  = 48
  special = false
}

resource "aws_ssm_parameter" "trainee_salt" {
  name        = "/${local.name}/trainee-salt"
  description = "HMAC salt for pseudonymous trainee ids (adaptive memory)."
  type        = "SecureString"
  value       = random_password.trainee_salt.result
}

data "aws_ssm_parameter" "twilio_auth_token" {
  name            = "/${local.name}/twilio-auth-token"
  with_decryption = false
}

# "Call me" button (owner-created SecureStrings; a revocable Twilio API key, not the auth token).
# The allow-list is personal phone numbers, so it lives in SSM, not in the repo or tfvars.
locals {
  call_me_params = var.call_me_enabled ? {
    TWILIO_ACCOUNT_SID       = "twilio-account-sid"
    TWILIO_API_KEY_SID       = "twilio-api-key-sid"
    TWILIO_API_KEY_SECRET    = "twilio-api-key-secret"
    PRETEXTER_CALL_ALLOWLIST = "call-allowlist"
  } : {}
}

data "aws_ssm_parameter" "call_me" {
  for_each        = local.call_me_params
  name            = "/${local.name}/${each.value}"
  with_decryption = false
}

data "aws_ssm_parameter" "anthropic_api_key" {
  name            = "/${local.name}/anthropic-api-key"
  with_decryption = false
}

# ---- service --------------------------------------------------------------------------------

module "service" {
  source                = "../../modules/fargate-wss-service"
  name                  = local.name
  vpc_id                = module.network.vpc_id
  vpc_cidr              = module.network.vpc_cidr
  private_subnet_ids    = module.network.private_subnet_ids
  image_tag             = var.image_tag
  desired_count         = var.desired_count
  cpu                   = 512 # spoken debrief + written scorecard threads alongside live turns
  memory                = 1024
  cpu_architecture      = "ARM64"
  edge_mode             = "cloudfront_default"
  alarm_topic_arn       = aws_sns_topic.alarms.arn
  task_role_policy_json = data.aws_iam_policy_document.task.json
  environment = {
    PRETEXTER_LOG_LEVEL            = "INFO"
    PRETEXTER_CAMPAIGN_TABLE       = aws_dynamodb_table.campaigns.name
    PRETEXTER_TURN_DETECTION       = "true"
    PRETEXTER_TURN_MIN_SILENCE     = "600"
    PRETEXTER_GENUINE_TTS_PROVIDER = "ElevenLabs"
    PRETEXTER_GENUINE_VOICE        = "21m00Tcm4TlvDq8ikWAM"
    PRETEXTER_FROM_NUMBER          = var.from_number
  }
  secrets = merge({
    TWILIO_AUTH_TOKEN         = data.aws_ssm_parameter.twilio_auth_token.arn
    ANTHROPIC_API_KEY         = data.aws_ssm_parameter.anthropic_api_key.arn
    PRETEXTER_DASHBOARD_TOKEN = aws_ssm_parameter.dashboard_token.arn
    PRETEXTER_TRAINEE_SALT    = aws_ssm_parameter.trainee_salt.arn
  }, { for k, d in data.aws_ssm_parameter.call_me : k => d.arn })
}

# ---- edge to ALB ---------------------------------------------------------------------------
# CloudFront VPC origins connect from CloudFront's origin-facing addresses, not from inside the
# VPC, so the vendored module's VPC-CIDR ingress rule alone gives a 504 at the edge. AWS docs:
# allow the managed prefix list com.amazonaws.global.cloudfront.origin-facing (or the
# CloudFront-VPCOrigins-Service-SG). The ALB stays internal; only CloudFront can route to it,
# and the app still rejects requests without the secret origin header.
# Remove once the module ships this rule upstream (awaab-line relay_core/modules > v0.1.0).

data "aws_ec2_managed_prefix_list" "cloudfront_origin_facing" {
  name = "com.amazonaws.global.cloudfront.origin-facing"
}

data "aws_security_group" "alb" {
  vpc_id = module.network.vpc_id
  name   = "${local.name}-alb"

  depends_on = [module.service]
}

resource "aws_vpc_security_group_ingress_rule" "alb_from_cloudfront" {
  security_group_id = data.aws_security_group.alb.id
  description       = "CloudFront VPC origin (origin-facing prefix list)"
  prefix_list_id    = data.aws_ec2_managed_prefix_list.cloudfront_origin_facing.id
  ip_protocol       = "tcp"
  from_port         = 80
  to_port           = 80
}

output "public_base_url" {
  description = "Point the Twilio number's voice webhook at <this>/twiml (POST)."
  value       = module.service.public_base_url
}

output "dashboard_url" {
  description = "Open <this>?key=<SSM /pretexter-demo/dashboard-token> once; a cookie keeps you in."
  value       = "${module.service.public_base_url}/dashboard"
}

output "ecr_repository_url" {
  value = module.service.ecr_repository_url
}

output "cluster_name" {
  value = module.service.cluster_name
}

output "service_name" {
  value = module.service.service_name
}
