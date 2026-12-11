output "vpc_id" {
  value = google_compute_network.zaum_vpc.id
}

output "postgres_instance_name" {
  value = google_sql_database_instance.zaum_postgres.name
}

output "backup_bucket" {
  value = google_storage_bucket.zaum_backups.name
}

output "host_instance_name" {
  value = google_compute_instance.zaum_host.name
}
