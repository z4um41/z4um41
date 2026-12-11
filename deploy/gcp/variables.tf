variable "project_id" {
  type        = string
  description = "Target GCP project ID"
}

variable "region" {
  type        = string
  default     = "us-central1"
  description = "GCP deployment region"
}

variable "zone" {
  type        = string
  default     = "us-central1-a"
  description = "GCP compute zone"
}

variable "name_prefix" {
  type        = string
  default     = "zaum-open"
  description = "Resource name prefix"
}

variable "subnet_cidr" {
  type        = string
  default     = "10.40.0.0/20"
  description = "Private VPC subnet CIDR"
}

variable "db_tier" {
  type        = string
  default     = "db-custom-2-4096"
  description = "Cloud SQL Postgres tier"
}

variable "host_machine_type" {
  type        = string
  default     = "e2-standard-4"
  description = "Compute Engine host machine type"
}

variable "boot_disk_gb" {
  type        = number
  default     = 100
  description = "Host VM boot disk size in GiB"
}
