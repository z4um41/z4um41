output "vpc_name" {
  value = google_compute_network.zaum_vpc.name
}

output "host_public_ip" {
  value       = google_compute_address.zaum_host_ip.address
  description = "Static external IPv4 for your DNS A record (e.g. app.example.com -> this IP)"
}

output "postgres_instance" {
  value = var.enable_cloud_sql ? google_sql_database_instance.zaum_postgres[0].connection_name : "local-docker-pgvector"
}

output "backup_bucket" {
  value = google_storage_bucket.zaum_backups.name
}

output "archives_bucket" {
  value = google_storage_bucket.agent_archives.name
}

output "runtime_service_account_email" {
  value = google_service_account.runtime.email
}

output "runtime_service_account_unique_id" {
  value       = google_service_account.runtime.unique_id
  description = "Pass this to deploy/aws var.bedrock_google_sa_unique_id for keyless cross-cloud AWS Bedrock OIDC"
}

output "backup_service_account_email" {
  value = google_service_account.pg_backup.email
}

output "github_wif_provider" {
  value = var.github_oidc_repository != "" ? google_iam_workload_identity_pool_provider.github[0].name : ""
}

output "being_archive_service_accounts" {
  value = { for k, sa in google_service_account.being_archive : k => sa.email }
}
