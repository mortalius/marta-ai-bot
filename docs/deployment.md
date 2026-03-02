# Deployment Guide

## Architecture

```
┌─────────────┐        ┌──────────────────────┐
│  VPS (OVH)  │        │  Railway (managed)    │
│             │        │                      │
│  Docker:    │◄──────►│  PostgreSQL 16        │
│    bot      │  TCP   │  hopper.proxy.rlwy.net│
│    (admin)  │        │                      │
└─────────────┘        └──────────────────────┘
```

- **Bot** runs as a Docker container on VPS, managed by systemd
- **PostgreSQL** is hosted on Railway (managed, no local postgres in prod)
- Bot connects to Railway PG via `DATABASE_URL` / `ADMIN_DATABASE_URL`

---

## 1. Install Docker (VPS first-time setup)

```bash
sudo apt-get remove -y docker docker-engine docker.io containerd runc 2>/dev/null

sudo apt-get update
sudo apt-get install -y ca-certificates curl gnupg

sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $(lsb_release -cs) stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin

sudo docker run --rm hello-world
```

## 2. Docker Hub login

```bash
docker login
# Credentials are saved in ~/.docker/config.json and persist across reboots.
# systemd service runs as root — uses /root/.docker/config.json.
```

## 3. Prepare directories and .env

```bash
sudo mkdir -p /opt/mortaibot/data
sudo mkdir -p /opt/mortaibot/logs

# Create .env with secrets (use values from .env.prod)
sudo tee /opt/mortaibot/.env << 'EOF'
TELEGRAM_BOT_TOKEN=<token>
OPENROUTER_API_KEY=<key>
OPENROUTER_MODEL=anthropic/claude-haiku-4.5
TAVILY_API_KEY=<key>
NEXARA_API_KEY=<key>

# PostgreSQL (Railway managed)
DATABASE_URL=postgresql+asyncpg://postgres:PASSWORD@hopper.proxy.rlwy.net:PORT/railway
ADMIN_DATABASE_URL=postgresql+psycopg2://postgres:PASSWORD@hopper.proxy.rlwy.net:PORT/railway

ADMIN_ENABLED=true
ADMIN_PASSWORD=<password>
EOF

sudo chmod 600 /opt/mortaibot/.env
```

Or copy from local machine:

```bash
just deploy-env-prod   # copies .env.prod → server:/opt/mortaibot/.env
```

## 4. Initialize PostgreSQL schema (first time only)

Schema is applied from your **local machine** directly to Railway PG:

```bash
# Install psql client if needed
sudo apt install postgresql-client

# Apply schema
psql "postgresql://postgres:PASSWORD@hopper.proxy.rlwy.net:PORT/railway" -f src/database/schema.sql

# Verify (should show 8 tables)
psql "postgresql://postgres:PASSWORD@hopper.proxy.rlwy.net:PORT/railway" -c "\dt"
```

> **Note:** Schema changes are applied manually. There is no auto-migration — run `schema.sql` or individual DDL statements when the schema changes.

## 5. Create systemd unit

```bash
sudo tee /etc/systemd/system/mortaibot.service << 'EOF'
[Unit]
Description=Marta AI Telegram Bot
After=docker.service network-online.target
Requires=docker.service
StartLimitIntervalSec=300
StartLimitBurst=5

[Service]
Type=simple
Restart=always
RestartSec=10
WorkingDirectory=/opt/mortaibot

ExecStartPre=/usr/bin/docker compose pull
ExecStart=/usr/bin/docker compose up
ExecStop=/usr/bin/docker compose down

[Install]
WantedBy=multi-user.target
EOF
```

## 6. Start the service

```bash
sudo systemctl daemon-reload
sudo systemctl enable mortaibot
sudo systemctl start mortaibot

# Verify
sudo systemctl status mortaibot
sudo journalctl -u mortaibot -f
```

## 7. Deploy workflow

### Regular deploy (code changes)

```bash
just deploy-full    # build → push → systemctl restart
```

This runs: `docker build` → `docker push` → SSH `systemctl restart mortaibot`.
The systemd unit does `docker compose pull` on start, so it picks up the new image.

### Config-only deploy

```bash
just deploy-env-prod    # copy .env.prod → server
just remote-restart     # restart to pick up new config
```

### Monitoring

```bash
just deploy-status      # systemctl status + recent logs
just remote-logs        # tail live logs
just remote-webadmin    # SSH tunnel admin dashboard to localhost:8080
```

## 8. Useful commands

```bash
# Manual restart
sudo systemctl restart mortaibot

# Logs (systemd)
sudo journalctl -u mortaibot --since "1 hour ago"

# Logs (application)
tail -f /opt/mortaibot/logs/bot.log

# PostgreSQL backup (from local machine)
pg_dump "postgresql://postgres:PASSWORD@hopper.proxy.rlwy.net:PORT/railway" > backup_$(date +%Y%m%d).sql

# PostgreSQL shell (from local machine)
psql "postgresql://postgres:PASSWORD@hopper.proxy.rlwy.net:PORT/railway"
```

## Volumes

| Host path | Container path | Purpose |
|---|---|---|
| `/opt/mortaibot/.env` | env-file | Bot configuration and secrets |
| `/opt/mortaibot/logs/` | `/app/logs` | Application logs |

> **Note:** No local PostgreSQL volume — database is managed by Railway.

## Important notes

- **Only one bot instance** can poll Telegram at a time. Stop local dev before starting remote, or vice versa.
- **Admin dashboard** is exposed on port 8080. Use `just remote-webadmin` to access via SSH tunnel.
- **Database** is external (Railway). No local postgres container runs in production.
- **Schema initialization** — Run `src/database/schema.sql` on first deploy or when DDL changes. Applied directly to Railway PG via `psql`.
- **docker-compose.yml** includes a `postgres` service for **local development only**. In production, only the `bot` service runs.
