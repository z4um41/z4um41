#!/usr/bin/env bash
# Idempotent Ubuntu 24.04 VPS hardening + Docker setup for ZAUM.
# Run as root (or via sudo) on a fresh Hetzner, DigitalOcean, or AWS EC2 Ubuntu host.
set -euo pipefail

if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
  echo "Run as root (e.g. sudo bash deploy/vps/harden-ubuntu.sh)" >&2
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive

echo "==> Updating apt packages and installing Docker, UFW, fail2ban, restic..."
apt-get update -y
apt-get install -y \
  ca-certificates \
  curl \
  fail2ban \
  git \
  gnupg \
  restic \
  ufw \
  unattended-upgrades

if ! command -v docker >/dev/null 2>&1; then
  apt-get install -y docker.io docker-compose-v2
fi
systemctl enable --now docker

echo "==> Configuring UFW firewall (allow SSH 22, HTTP 80, HTTPS 443 only)..."
ufw default deny incoming
ufw default allow outgoing
ufw allow OpenSSH
ufw allow 80/tcp
ufw allow 443/tcp
ufw allow 443/udp
ufw --force enable

echo "==> Enabling fail2ban and unattended security upgrades..."
systemctl enable --now fail2ban
dpkg-reconfigure -f noninteractive unattended-upgrades || true

echo "==> Done. Firewall status:"
ufw status verbose
