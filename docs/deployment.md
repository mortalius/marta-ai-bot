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
sudo mkdir -p /opt/mortaibot/claude-sessions

# Create .env with secrets
sudo tee /opt/mortaibot/.env << 'EOF'
TELEGRAM_BOT_TOKEN=<token>
ANTHROPIC_API_KEY=<key>
CLAUDE_MODEL=claude-haiku-4-5-20251001
TAVILY_API_KEY=<key>
NEXARA_API_KEY=<key>
ADMIN_PASSWORD=<password>
EOF

sudo chmod 600 /opt/mortaibot/.env
```

Or copy from local machine using justfile:

```bash
just deploy-all        # copies .env, database, and claude sessions
just deploy-env        # copies only .env and database
just deploy-sessions   # copies only claude SDK sessions
```

## 4. Create systemd unit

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

ExecStartPre=-/usr/bin/docker stop mortaibot
ExecStartPre=-/usr/bin/docker rm mortaibot
ExecStartPre=/usr/bin/docker pull mortalius/mortaibot:latest

ExecStart=/usr/bin/docker run --rm \
    --name mortaibot \
    --env-file /opt/mortaibot/.env \
    -v /opt/mortaibot/data:/app/data \
    -v /opt/mortaibot/logs:/app/logs \
    -v /opt/mortaibot/claude-sessions:/root/.claude \
    -p 8080:8080 \
    mortalius/mortaibot:latest

ExecStop=/usr/bin/docker stop mortaibot

[Install]
WantedBy=multi-user.target
EOF
```

## 5. Start the service

```bash
sudo systemctl daemon-reload
sudo systemctl enable mortaibot
sudo systemctl start mortaibot

# Verify
sudo systemctl status mortaibot
sudo journalctl -u mortaibot -f
```

## 6. Useful commands

```bash
# Update image and restart
sudo systemctl restart mortaibot

# Logs (systemd)
sudo journalctl -u mortaibot --since "1 hour ago"

# Logs (application)
tail -f /opt/mortaibot/logs/bot.log

# Backup database
cp /opt/mortaibot/data/bot_database.db /opt/mortaibot/data/bot_database.db.bak_$(date +%Y%m%d)
```

## Volumes

| Host path | Container path | Purpose |
|---|---|---|
| `/opt/mortaibot/.env` | env-file | Bot configuration and secrets |
| `/opt/mortaibot/data/` | `/app/data` | SQLite database |
| `/opt/mortaibot/logs/` | `/app/logs` | Application logs |
| `/opt/mortaibot/claude-sessions/` | `/root/.claude` | Claude Agent SDK session files (conversation history) |

## Important notes

- **Claude SDK sessions** are stored as local files in `~/.claude/`. Without the volume, sessions are lost on container restart and stale session IDs in DB cause `ProcessError: exit code 1`. The bot handles this gracefully by falling back to a fresh session, but mounting the volume preserves conversation history across restarts.
- **Only one bot instance** can poll Telegram at a time. Stop local dev before starting remote, or vice versa.
- **Admin dashboard** is exposed on port 8080. Consider adding a reverse proxy (nginx/caddy) with TLS for production.
