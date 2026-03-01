# Deployment Guide — Ubuntu 22 + Docker + systemd

## 1. Install Docker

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

# Create .env with secrets
sudo tee /opt/mortaibot/.env << 'EOF'
TELEGRAM_BOT_TOKEN=<token>
OPENROUTER_API_KEY=<key>
OPENROUTER_MODEL=anthropic/claude-haiku-4.5
TAVILY_API_KEY=<key>
NEXARA_API_KEY=<key>
ADMIN_PASSWORD=<password>
POSTGRES_PASSWORD=<strong_password>
DATABASE_URL=postgresql+asyncpg://marta:<strong_password>@postgres:5432/marta
ADMIN_DATABASE_URL=postgresql+psycopg2://marta:<strong_password>@postgres:5432/marta
EOF

sudo chmod 600 /opt/mortaibot/.env
```

Or copy from local machine using justfile:

```bash
just deploy-env   # copies .env and database
```

## 4. Initialize PostgreSQL schema

After starting the stack for the first time, apply the schema:

```bash
# Start only postgres first
cd /opt/mortaibot && docker compose up -d postgres

# Apply schema DDL
docker compose exec postgres psql -U marta -d marta -f /dev/stdin < scripts/schema.sql

# Then start the bot
docker compose up -d
```

## 5. Create systemd unit (docker compose)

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

From your local machine with `just`:

```bash
just deploy          # build + push + restart remote service
just deploy-status   # check remote service status + recent logs
just deploy-logs     # tail remote logs live
```

## 8. Useful commands

```bash
# Manual update and restart
sudo systemctl restart mortaibot

# Logs (systemd)
sudo journalctl -u mortaibot --since "1 hour ago"

# Logs (application)
tail -f /opt/mortaibot/logs/bot.log

# PostgreSQL backup
docker compose exec postgres pg_dump -U marta marta > backup_$(date +%Y%m%d).sql

# PostgreSQL shell
docker compose exec postgres psql -U marta -d marta
```

## Volumes

| Host path / Docker volume | Container path | Purpose |
|---|---|---|
| `/opt/mortaibot/.env` | env-file | Bot configuration and secrets |
| `pgdata` (Docker volume) | `/var/lib/postgresql/data` | PostgreSQL data |
| `/opt/mortaibot/logs/` | `/app/logs` | Application logs |

## Important notes

- **Only one bot instance** can poll Telegram at a time. Stop local dev before starting remote, or vice versa.
- **Admin dashboard** is exposed on port 8080. Consider adding a reverse proxy (nginx/caddy) with TLS for production.
- **Database persistence** — PostgreSQL data lives in the `pgdata` Docker volume. Use `docker compose down` (without `-v`) to preserve data.
- **Schema initialization** — Run `scripts/schema.sql` on first deploy. The bot's `create_tables()` can also create tables via SQLAlchemy metadata, but the schema.sql includes indexes, triggers, and extensions that SQLAlchemy doesn't generate.
