locals {
  emulator_account = "000000000000"
  tags             = { project = "undercover" }
}

data "aws_caller_identity" "current" {}

resource "aws_security_group" "db" {
  name        = "undercover-db"
  description = "Postgres for UnderCover; TLS and a long password protect it"
  tags        = local.tags

  ingress {
    description = "Postgres from Lambda and AgentCore Runtime, which have no fixed addresses"
    from_port   = 5432
    to_port     = 5432
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  lifecycle {
    precondition {
      condition     = (var.target == "emulator") == (data.aws_caller_identity.current.account_id == local.emulator_account)
      error_message = "The ${var.target} target reached account ${data.aws_caller_identity.current.account_id}. Nothing was changed."
    }
  }
}

resource "aws_db_parameter_group" "db" {
  name   = "undercover-postgres17"
  family = "postgres17"
  tags   = local.tags

  parameter {
    name  = "rds.force_ssl"
    value = "1"
  }
}

resource "aws_db_instance" "db" {
  identifier     = "undercover"
  engine         = "postgres"
  engine_version = "17"
  instance_class = var.instance_class

  allocated_storage = 20
  storage_type      = "gp3"
  storage_encrypted = true

  db_name  = "undercover"
  username = "undercover"
  password = var.db_password

  parameter_group_name   = aws_db_parameter_group.db.name
  vpc_security_group_ids = [aws_security_group.db.id]
  publicly_accessible    = true
  multi_az               = false

  backup_retention_period  = 0
  delete_automated_backups = true
  skip_final_snapshot      = true
  deletion_protection      = false
  apply_immediately        = true

  tags = local.tags
}
