# Regression: everything a count depends on must be known at plan (mocked providers, no AWS).
# Fails with "Invalid count argument" if the service task policy uses apply-time ARNs.
mock_provider "aws" {
  mock_data "aws_ec2_managed_prefix_list" {
    defaults = { id = "pl-3b927c52" }
  }
  mock_data "aws_availability_zones" {
    defaults = { names = ["us-east-1a", "us-east-1b"] }
  }
  mock_data "aws_ssm_parameter" {
    defaults = { arn = "arn:aws:ssm:us-east-1:123456789012:parameter/x" }
  }
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
  mock_data "aws_region" {
    defaults = { region = "us-east-1" }
  }
  mock_data "aws_partition" {
    defaults = { partition = "aws" }
  }
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{}" }
  }
}
mock_provider "random" {}
variables {
  owner       = "test"
  alarm_email = "a@example.com"
  image_tag   = "abc"
}
run "plan" {
  command = plan
}

run "plan_with_call_me" {
  command = plan
  variables {
    call_me_enabled = true
  }
  assert {
    condition     = length(data.aws_ssm_parameter.call_me) == 4
    error_message = "Call me needs the account SID, API key SID and secret, and the allow-list."
  }
}
