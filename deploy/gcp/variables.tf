variable "project_id" {
  type        = string
  description = "Target GCP project ID"
}

variable "region" {
  type        = string
  default     = "us-west1"
  description = "GCP deployment region"
}

variable "zone" {
  type        = string
  default     = "us-west1-b"
  description = "GCP compute zone"
}

variable "name_prefix" {
  type        = string
  default     = "agent"
  description = "Neutral resource name prefix (set to your personal or business slug)"
}

variable "domain" {
  type        = string
  default     = ""
  description = "Your personal or business domain (e.g. assistant.example.com) passed to the host VM"
}

variable "tls_email" {
  type        = string
  default     = ""
  description = "Email address for automatic Let's Encrypt TLS certificate notices"
}

variable "secret_prefix" {
  type        = string
  default     = ""
  description = "Optional prefix for Secret Manager secret IDs (leave empty to use standard slugs like anthropic-api-key)"
}

variable "secret_names" {
  type = list(string)
  default = [
    "anthropic-api-key",
    "openai-api-key",
    "gemini-api-key",
    "openrouter-api-key",
    "huggingface-api-key",
    "elevenlabs-api-key",
    "elevenlabs-voice-id",
  ]
  description = "Secret Manager secret slugs created and granted to the keyless runtime service account"
}

variable "github_oidc_repository" {
  type        = string
  default     = ""
  description = "Optional GitHub repository (owner/repo) allowed to authenticate via keyless OIDC Workload Identity Federation"
}

variable "subnet_cidr" {
  type        = string
  default     = "10.40.0.0/20"
  description = "Private VPC subnet CIDR"
}

variable "ssh_source_cidr" {
  type        = string
  default     = "35.235.240.0/20"
  description = "CIDR allowed to SSH into the host VM (defaults to Google IAP SSH range)"
}

variable "enable_cloud_sql" {
  type        = bool
  default     = false
  description = "Provision managed Cloud SQL PostgreSQL 17 with PITR (false = use Docker pgvector on host VM)"
}

variable "db_tier" {
  type        = string
  default     = "db-custom-2-4096"
  description = "Cloud SQL Postgres tier (used only when enable_cloud_sql = true)"
}

variable "host_machine_type" {
  type        = string
  default     = "e2-medium"
  description = "Compute Engine host machine type (e2-small for personal, e2-medium/e2-standard-4 for multi-person)"
}

variable "boot_disk_gb" {
  type        = number
  default     = 100
  description = "Host VM boot disk size in GiB"
}

variable "nightly_backup_retention_days" {
  type        = number
  default     = 30
  description = "Retention period in days for nightly/ database dumps in GCS"
}

variable "beings" {
  type        = list(string)
  default     = ["prime"]
  description = "List of being slugs to provision isolated GCS archive prefixes and Ed25519 Secret Manager slots for"
}
