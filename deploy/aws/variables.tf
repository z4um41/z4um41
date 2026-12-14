variable "region" {
  type        = string
  default     = "us-west-2"
  description = "AWS deployment region"
}

variable "name_prefix" {
  type        = string
  default     = "agent"
  description = "Neutral resource name prefix (set to your personal or business slug)"
}

variable "vpc_cidr" {
  type        = string
  default     = "10.50.0.0/16"
  description = "VPC CIDR block"
}

variable "private_subnet_a_cidr" {
  type        = string
  default     = "10.50.1.0/24"
  description = "Private subnet A CIDR"
}

variable "private_subnet_b_cidr" {
  type        = string
  default     = "10.50.2.0/24"
  description = "Private subnet B CIDR"
}

variable "ssh_source_cidr" {
  type        = string
  default     = ""
  description = "Optional CIDR allowed to SSH on port 22 (leave empty to disable direct SSH and use SSM Session Manager)"
}

variable "enable_rds" {
  type        = bool
  default     = false
  description = "Provision managed RDS PostgreSQL 17 (false = use Docker pgvector on EC2 host)"
}

variable "db_instance_class" {
  type        = string
  default     = "db.t4g.medium"
  description = "RDS PostgreSQL instance class (used only when enable_rds = true)"
}

variable "db_allocated_gb" {
  type        = number
  default     = 50
  description = "RDS allocated storage in GiB"
}

variable "host_ami_id" {
  type        = string
  description = "Ubuntu 24.04 AMI ID for the ZAUM host EC2 instance"
}

variable "host_instance_type" {
  type        = string
  default     = "t4g.medium"
  description = "EC2 host instance type (t4g.small/t4g.medium for personal, t4g.large for multi-person)"
}

variable "root_volume_gb" {
  type        = number
  default     = 100
  description = "EC2 root EBS volume size in GiB"
}

variable "nightly_backup_retention_days" {
  type        = number
  default     = 30
  description = "Retention period in days for nightly/ database dumps in S3"
}

variable "bedrock_google_sa_unique_id" {
  type        = string
  default     = ""
  description = "Optional Google Service Account unique ID allowed to assume the keyless Bedrock IAM role via OIDC"
}
