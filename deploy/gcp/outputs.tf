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

output "backup_service_account_email" {
  value = google_service_account.pg_backup.email
}

output "being_archive_service_accounts" {
  value = { for k, sa in google_service_account.being_archive : k => sa.email }
}
