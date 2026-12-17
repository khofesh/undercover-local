variable "target" {
  description = "emulator or aws: which account this state belongs to"
  type        = string

  validation {
    condition     = contains(["emulator", "aws"], var.target)
    error_message = "target must be emulator or aws."
  }
}

variable "region" {
  type    = string
  default = "us-east-1"
}

variable "instance_class" {
  type    = string
  default = "db.t4g.micro"
}

variable "db_password" {
  description = "DB_PASSWORD from .env, passed as TF_VAR_db_password"
  type        = string
  sensitive   = true

  validation {
    condition     = length(var.db_password) >= 20 && can(regex("^[A-Za-z0-9_.~-]+$", var.db_password))
    error_message = "DB_PASSWORD must be at least 20 letters, digits or - _ . ~ characters."
  }
}
