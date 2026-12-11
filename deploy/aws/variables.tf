variable "region" {
  type        = string
  default     = "us-west-2"
  description = "AWS deployment region"
}

variable "name_prefix" {
  type        = string
  default     = "zaum-open"
  description = "Resource name prefix"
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

variable "db_instance_class" {
  type        = string
  default     = "db.t4g.medium"
  description = "RDS PostgreSQL instance class"
}

variable "db_allocated_gb" {
  type        = number
  default     = 50
  description = "RDS allocated storage in GiB"
}

variable "host_ami_id" {
  type        = string
  description = "Debian/Ubuntu AMI ID for the ZAUM host EC2 instance"
}

variable "host_instance_type" {
  type        = string
  default     = "t3.large"
  description = "EC2 host instance type"
}

variable "root_volume_gb" {
  type        = number
  default     = 100
  description = "EC2 root EBS volume size in GiB"
}
