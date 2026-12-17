# The emulator ignores the port setting, so the port comes from the endpoint.
output "host" {
  value = aws_db_instance.db.address
}

output "port" {
  value = tonumber(split(":", aws_db_instance.db.endpoint)[1])
}

output "database" {
  value = aws_db_instance.db.db_name
}

output "username" {
  value = aws_db_instance.db.username
}
