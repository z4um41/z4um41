# ZAUM — Single-Host VPS Production Deploy Kit

The fastest, lowest-cost way to run a live, sovereign ZAUM deployment on your own domain (for yourself or for a hosted deployment) with **automatic HTTPS**, **WebSocket voice streaming**, **Matrix Synapse**, and **encrypted off-box backups**.

Works on any Ubuntu 24.04 VPS:
- **Hetzner Cloud** (recommended for speed-per-dollar): `CPX31` (4 vCPU / 8 GB RAM / 160 GB NVMe, ~\$16/mo) or `CPX41` (8 vCPU / 16 GB RAM, ~\$30/mo)
- **DigitalOcean / Linode / Vultr**: 4 vCPU / 8 GB Droplet
- **Single AWS EC2**: `t4g.medium` or `t4g.large` (same single-host simplicity inside AWS; graduate to [`deploy/aws/`](../aws/) when you need RDS/VPC)

---

## 1. Point DNS to your VPS

Create an `A` record pointing your domain to the VPS public IPv4 address:

| Type | Name | Value | Proxy |
|------|------|-------|-------|
| `A` | `@` (e.g. `zaum.example.com`) | `<VPS_PUBLIC_IP>` | DNS-only (if using Cloudflare, grey cloud so Caddy handles TLS + WebSockets directly) |

---

## 2. Harden the VPS & install Docker (2 minutes)

SSH into your fresh Ubuntu 24.04 VPS:

```bash
git clone https://github.com/z4um41/z4um41.git /opt/zaum
cd /opt/zaum
sudo bash deploy/vps/harden-ubuntu.sh
```

This installs Docker + Compose v2 + `restic`, enables `fail2ban` + unattended security upgrades, and locks `ufw` to ports `22`, `80`, and `443` only.

---

## 3. Configure `.env`

```bash
cp deploy/vps/env.prod.example .env
chmod 600 .env
nano .env
```

Set at minimum:
- `ZAUM_DOMAIN` (e.g. `zaum.example.com`)
- `ZAUM_EMAIL` (for Let's Encrypt certificate notices)
- Your LLM key(s) (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, or `OPENROUTER_API_KEY`)
- `ELEVENLABS_API_KEY` + `ELEVENLABS_VOICE_ID` (for live voice on iOS/browser)

---

## 4. Launch with automatic HTTPS

```bash
docker compose -f compose.yaml -f deploy/vps/compose.prod.yaml up -d --build
```

Verify health:

```bash
docker compose -f compose.yaml -f deploy/vps/compose.prod.yaml ps
curl -fsS "https://${ZAUM_DOMAIN}/healthz"
```

Retrieve your generated Owner Token (for the Owner Console and iOS app):

```bash
cat .zaum-data/credentials/owner-token
```

---

## 5. Connect the iOS App

Open the ZAUM iOS app → **Settings / Onboarding**:
- **API URL:** `https://<your-domain>`
- **Face URL:** `https://<your-domain>` (Caddy automatically routes `/ws/voice`, `/v1/face/*`, and `/twilio/*` to `face-outside`)
- **Owner Token:** paste the value from `.zaum-data/credentials/owner-token`

---

## 6. Enable Nightly Off-Box Backups (Recommended)

Add `RESTIC_REPOSITORY`, `RESTIC_PASSWORD`, `AWS_ACCESS_KEY_ID`, and `AWS_SECRET_ACCESS_KEY` (works with Cloudflare R2, AWS S3, or Backblaze B2) to `.env`, test once, and add a cron job:

```bash
sudo bash /opt/zaum/deploy/vps/backup.sh
echo "15 3 * * * root /opt/zaum/deploy/vps/backup.sh >> /var/log/zaum-backup.log 2>&1" | sudo tee /etc/cron.d/zaum-backup
```

---

## What Caddy routes automatically

| Path on `https://<your-domain>` | Upstream container |
|---------------------------------|--------------------|
| `/ws/voice`, `/ws/voice/*`, `/v1/face/*`, `/twilio/*` | `face-outside:8090` (WebSockets + Twilio POTS/SMS) |
| `/_matrix/*` | `synapse:8008` |
| Everything else (`/`, `/v1/*`, `/healthz`, Owner Console) | `zaum-api:8000` |

Internal ports (`8000`, `8008`, `8090`) are bound to `127.0.0.1` only — nothing except Caddy (`80`/`443`) is exposed to the public internet.
