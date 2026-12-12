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

resource "google_sql_database_instance" "zaum_postgres" {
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

resource "google_storage_bucket" "zaum_backups" {
  name                        = "${var.project_id}-${var.name_prefix}-backups"
  location                    = var.region
  uniform_bucket_level_access = true
  force_destroy               = false
  versioning {
    enabled = true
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

  boot_disk {
    initialize_params {
      image = "debian-cloud/debian-12"
      size  = var.boot_disk_gb
    }
  }

  network_interface {
    subnetwork = google_compute_subnetwork.zaum_subnet.id
  }

  metadata_startup_script = <<-EOT
    #!/usr/bin/env bash
    set -euo pipefail
    apt-get update && apt-get install -y docker.io docker-compose-v2 git
    systemctl enable --now docker
  EOT
}
