terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

provider "aws" {
  region = var.region
}

data "aws_caller_identity" "current" {}

resource "aws_vpc" "zaum_vpc" {
  cidr_block           = var.vpc_cidr
  enable_dns_hostnames = true
  enable_dns_support   = true
  tags = {
    Name = "${var.name_prefix}-vpc"
  }
}

resource "aws_subnet" "zaum_private_a" {
  vpc_id            = aws_vpc.zaum_vpc.id
  cidr_block        = var.private_subnet_a_cidr
  availability_zone = "${var.region}a"
  tags = {
    Name = "${var.name_prefix}-private-a"
  }
}

resource "aws_subnet" "zaum_private_b" {
  vpc_id            = aws_vpc.zaum_vpc.id
  cidr_block        = var.private_subnet_b_cidr
  availability_zone = "${var.region}b"
  tags = {
    Name = "${var.name_prefix}-private-b"
  }
}

resource "aws_security_group" "zaum_host" {
  name        = "${var.name_prefix}-host-sg"
  description = "Allow HTTPS/HTTP for Caddy and restricted SSH"
  vpc_id      = aws_vpc.zaum_vpc.id

  ingress {
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  ingress {
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  ingress {
    from_port   = 443
    to_port     = 443
    protocol    = "udp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  dynamic "ingress" {
    for_each = var.ssh_source_cidr != "" ? [var.ssh_source_cidr] : []
    content {
      from_port   = 22
      to_port     = 22
      protocol    = "tcp"
      cidr_blocks = [ingress.value]
    }
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = {
    Name = "${var.name_prefix}-host-sg"
  }
}

resource "aws_db_subnet_group" "zaum_db_subnets" {
  count      = var.enable_rds ? 1 : 0
  name       = "${var.name_prefix}-db-subnets"
  subnet_ids = [aws_subnet.zaum_private_a.id, aws_subnet.zaum_private_b.id]
}

# Optional managed RDS PostgreSQL 17 (set enable_rds = true for managed DB;
# leave false for lowest-cost single-EC2 mode running Postgres 17 pgvector in Docker Compose).
resource "aws_db_instance" "zaum_postgres" {
  count                   = var.enable_rds ? 1 : 0
  identifier              = "${var.name_prefix}-postgres"
  engine                  = "postgres"
  engine_version          = "17"
  instance_class          = var.db_instance_class
  allocated_storage       = var.db_allocated_gb
  db_subnet_group_name    = aws_db_subnet_group.zaum_db_subnets[0].name
  publicly_accessible     = false
  storage_encrypted       = true
  backup_retention_period = 7
  skip_final_snapshot     = false
}

resource "aws_s3_bucket" "zaum_backups" {
  bucket_prefix = "${var.name_prefix}-backups-"
}

resource "aws_s3_bucket_public_access_block" "zaum_backups" {
  bucket                  = aws_s3_bucket.zaum_backups.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "zaum_backups" {
  bucket = aws_s3_bucket.zaum_backups.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "zaum_backups" {
  bucket = aws_s3_bucket.zaum_backups.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "zaum_backups" {
  bucket = aws_s3_bucket.zaum_backups.id
  rule {
    id     = "expire-nightly-dumps"
    status = "Enabled"
    filter {
      prefix = "nightly/"
    }
    expiration {
      days = var.nightly_backup_retention_days
    }
  }
}

resource "aws_secretsmanager_secret" "host_admin_token" {
  name = "${var.name_prefix}-host-admin-token"
}

resource "aws_instance" "zaum_host" {
  ami                    = var.host_ami_id
  instance_type          = var.host_instance_type
  subnet_id              = aws_subnet.zaum_private_a.id
  vpc_security_group_ids = [aws_security_group.zaum_host.id]

  root_block_device {
    encrypted   = true
    volume_size = var.root_volume_gb
  }

  user_data = <<-EOT
    #!/usr/bin/env bash
    set -euo pipefail
    apt-get update && apt-get install -y docker.io docker-compose-v2 git restic ufw fail2ban
    systemctl enable --now docker
  EOT

  tags = {
    Name = "${var.name_prefix}-host"
  }
}
