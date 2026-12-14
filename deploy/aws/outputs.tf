output "vpc_id" {
  value = aws_vpc.zaum_vpc.id
}

output "rds_endpoint" {
  value = var.enable_rds ? aws_db_instance.zaum_postgres[0].endpoint : "local-docker-pgvector"
}

output "backup_bucket" {
  value = aws_s3_bucket.zaum_backups.id
}

output "host_instance_id" {
  value = aws_instance.zaum_host.id
}

output "bedrock_role_arn" {
  value = var.bedrock_google_sa_unique_id != "" ? aws_iam_role.zaum_bedrock[0].arn : ""
}
