mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }

  mock_resource "aws_db_instance" {
    defaults = { endpoint = "undercover.example.us-east-1.rds.amazonaws.com:5432" }
  }
}

variables {
  db_password = "a-test-password-that-is-long"
}

run "aws_plan_is_safe_to_pay_for" {
  command = plan

  variables {
    target = "aws"
  }

  assert {
    condition     = one([for p in aws_db_parameter_group.db.parameter : p.value if p.name == "rds.force_ssl"]) == "1"
    error_message = "TLS must be forced on."
  }

  assert {
    condition     = aws_db_instance.db.storage_encrypted
    error_message = "Storage must be encrypted."
  }

  assert {
    condition     = alltrue([for t in [aws_db_instance.db.tags, aws_security_group.db.tags, aws_db_parameter_group.db.tags] : t["project"] == "undercover"])
    error_message = "Every resource is tagged project = undercover."
  }

  assert {
    condition     = aws_db_instance.db.skip_final_snapshot && aws_db_instance.db.backup_retention_period == 0 && aws_db_instance.db.delete_automated_backups
    error_message = "No final snapshot or backups may be left behind."
  }

  assert {
    condition     = aws_db_instance.db.instance_class == "db.t4g.micro" && !aws_db_instance.db.multi_az
    error_message = "One small single-AZ instance."
  }
}

run "aws_refuses_the_emulator_account" {
  command = plan

  variables {
    target = "aws"
  }

  override_data {
    target = data.aws_caller_identity.current
    values = { account_id = "000000000000" }
  }

  expect_failures = [aws_security_group.db]
}

run "emulator_refuses_a_real_account" {
  command = plan

  variables {
    target = "emulator"
  }

  expect_failures = [aws_security_group.db]
}

run "short_password_refused" {
  command = plan

  variables {
    target      = "aws"
    db_password = "short"
  }

  expect_failures = [var.db_password]
}
