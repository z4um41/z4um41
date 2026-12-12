output "vpc_id" {
  value = aws_vpc.zaum_vpc.id
}

output "postgres_endpoint" {
  value = aws_db_instance.zaum_postgres.endpoint
}

output "backup_bucket" {
  value = aws_s3_bucket.zaum_backups.bucket
}

output "host_instance_id" {
  value = aws_instance.zaum_host.id
}
