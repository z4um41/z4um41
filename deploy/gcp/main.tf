terraform {
  required_version = ">= 1.6"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

resource "google_compute_network" "zaum_vpc" {
  name                    = "${var.name_prefix}-vpc"
  auto_create_subnetworks = false
}

resource "google_compute_subnetwork" "zaum_subnet" {
  name          = "${var.name_prefix}-subnet"
  ip_cidr_range = var.subnet_cidr
  region        = var.region
  network       = google_compute_network.zaum_vpc.id
}

resource "google_compute_address" "zaum_host_ip" {
  name   = "${var.name_prefix}-ip"
  region = var.region
}

resource "google_compute_firewall" "zaum_https" {
  name    = "${var.name_prefix}-allow-https"
  network = google_compute_network.zaum_vpc.name

  allow {
    protocol = "tcp"
    ports    = ["80", "443"]
  }
  allow {
    protocol = "udp"
    ports    = ["443"]
  }

  source_ranges = ["0.0.0.0/0"]
  target_tags   = ["${var.name_prefix}-host"]
}

resource "google_compute_firewall" "zaum_ssh" {
  name    = "${var.name_prefix}-allow-ssh"
  network = google_compute_network.zaum_vpc.name

  allow {
    protocol = "tcp"
    ports    = ["22"]
  }

  # Defaults to Google IAP SSH range (35.235.240.0/20) so port 22 is never exposed publicly.
  source_ranges = [var.ssh_source_cidr]
  target_tags   = ["${var.name_prefix}-host"]
}

# Optional managed Cloud SQL PostgreSQL 17 (set enable_cloud_sql = true for managed DB + PITR;
# leave false for lowest-cost single-VM mode running Postgres 17 pgvector inside Docker Compose).
resource "google_sql_database_instance" "zaum_postgres" {
  count            = var.enable_cloud_sql ? 1 : 0
  name             = "${var.name_prefix}-postgres"
  database_version = "POSTGRES_17"
  region           = var.region

  settings {
    tier = var.db_tier
    ip_configuration {
      ipv4_enabled = false
    }
    backup_configuration {
      enabled                        = true
      point_in_time_recovery_enabled = true
    }
  }
  deletion_protection = true
}

# Hardened backup bucket: append-only nightly dumps + prefix-scoped continuous archives.
resource "google_storage_bucket" "zaum_backups" {
  name                        = "${var.project_id}-${var.name_prefix}-backups"
  location                    = var.region
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false

  versioning {
    enabled = true
  }

  soft_delete_policy {
    retention_duration_seconds = 604800
  }

  lifecycle_rule {
    action {
      type = "Delete"
    }
    condition {
      age            = var.nightly_backup_retention_days
      matches_prefix = ["nightly/"]
    }
  }
}

resource "google_service_account" "pg_backup" {
  account_id   = "${var.name_prefix}-pg-backup"
  display_name = "Least-privilege Postgres & 3d witness backup uploader"
}

# Nightly dump scripts only ever create new objects; they cannot overwrite or delete prior backups.
resource "google_storage_bucket_iam_member" "pg_backup_create" {
  bucket = google_storage_bucket.zaum_backups.name
  role   = "roles/storage.objectCreator"
  member = "serviceAccount:${google_service_account.pg_backup.email}"
}

# Continuous archive tools (e.g. pgBackRest / restic) may read, list, and expire only under pgbackrest/.
resource "google_storage_bucket_iam_member" "pg_backup_archive_prefix" {
  bucket = google_storage_bucket.zaum_backups.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.pg_backup.email}"
  condition {
    title       = "pgbackrest-prefix-only"
    description = "Continuous archive tooling may manage objects only under pgbackrest/"
    expression  = "resource.type == \"storage.googleapis.com/Bucket\" || resource.name.startsWith(\"projects/_/buckets/${google_storage_bucket.zaum_backups.name}/objects/pgbackrest/\")"
  }
}

resource "google_storage_bucket_iam_member" "runtime_backup_create" {
  bucket = google_storage_bucket.zaum_backups.name
  role   = "roles/storage.objectCreator"
  member = "serviceAccount:${google_service_account.runtime.email}"
}

resource "google_storage_bucket_iam_member" "runtime_backup_archive_prefix" {
  bucket = google_storage_bucket.zaum_backups.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.runtime.email}"
  condition {
    title       = "pgbackrest-prefix-only"
    description = "Continuous archive tooling may manage objects only under pgbackrest/"
    expression  = "resource.type == \"storage.googleapis.com/Bucket\" || resource.name.startsWith(\"projects/_/buckets/${google_storage_bucket.zaum_backups.name}/objects/pgbackrest/\")"
  }
}

resource "google_secret_manager_secret" "host_admin_token" {
  secret_id = "${var.name_prefix}-host-admin-token"
  replication {
    auto {}
  }
}

resource "google_compute_instance" "zaum_host" {
  name         = "${var.name_prefix}-host"
  machine_type = var.host_machine_type
  zone         = var.zone
  tags         = ["${var.name_prefix}-host"]

  boot_disk {
    initialize_params {
      image = "ubuntu-os-cloud/ubuntu-2404-lts-amd64"
      size  = var.boot_disk_gb
    }
  }

  network_interface {
    subnetwork = google_compute_subnetwork.zaum_subnet.id
    access_config {
      nat_ip = google_compute_address.zaum_host_ip.address
    }
  }

  service_account {
    email  = google_service_account.runtime.email
    scopes = ["cloud-platform"]
  }

  metadata = {
    app-domain    = var.domain
    tls-email     = var.tls_email
    secret-prefix = var.secret_prefix
  }

  metadata_startup_script = <<-EOT
    #!/usr/bin/env bash
    set -euo pipefail
    apt-get update && apt-get install -y docker.io docker-compose-v2 git restic ufw fail2ban
    systemctl enable --now docker
  EOT
}
