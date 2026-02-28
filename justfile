set dotenv-load
set dotenv-filename := ".env.dev"

set shell := ["bash", "-euo", "pipefail", "-c"]

# Project metadata
project := "mortaibot"

# Registry (override via .env or env vars)
registry := env("DOCKER_REGISTRY", "mortalius")
image    := registry + "/" + project

# Remote server
ssh_key  := "../../id_rsa.mort"
ssh_host := env("DEPLOY_HOST", "claude@72.56.108.191")
tag      := `git rev-parse --short HEAD 2>/dev/null || echo "latest"`

# --- Info ---

# List available recipes
default:
    @just --list

### --- Local development ---

# Run bot locally (no Docker)
run-dev:
    uv run python -m src.main

### --- Build & deploy ---

# Build Docker image (tagged with git sha + latest)
build:
    docker build -t {{ image }}:{{ tag }} -t {{ image }}:latest .

# Push image to registry (build + push)
push: build
    docker push {{ image }}:{{ tag }}
    docker push {{ image }}:latest
    @echo "Pushed {{ image }}:{{ tag }} and {{ image }}:latest to registry"

# Pull latest image from registry
pull:
    docker pull {{ image }}:latest

# Copy .env.prod and database to remote server
# deploy-env:
#     sudo scp -i {{ ssh_key }} .env.prod {{ ssh_host }}:/opt/mortaibot/.env
#     sudo scp -i {{ ssh_key }} data/bot_database.db {{ ssh_host }}:/opt/mortaibot/data/
#     @echo "Copied .env.prod and database to remote server"

# Full deploy: build, push, copy .env and database, restart remote service
deploy-full: push
    sudo ssh -i {{ ssh_key }} {{ ssh_host }} "sudo systemctl restart mortaibot"
    @echo "Deployed {{ image }}:{{ tag }} and restarted service"

# Copy only .env.prod to remote server (for config updates without redeploying image)
deploy-env-prod:
    sudo scp -i {{ ssh_key }} .env.prod {{ ssh_host }}:/opt/mortaibot/.env
    @echo "Copied .env.prod to remote server"

# Show remote service status and recent logs
deploy-status:
    sudo ssh -i {{ ssh_key }} {{ ssh_host }} "sudo systemctl status mortaibot; echo '---'; sudo journalctl -u mortaibot --no-pager -n 20"

# Show remote live logs
remote-logs:
    sudo ssh -i {{ ssh_key }} {{ ssh_host }} "sudo journalctl -u mortaibot -f"

remote-restart:
    sudo ssh -i {{ ssh_key }} {{ ssh_host }} "sudo systemctl restart mortaibot"
    @echo "Restarted remote service"
    just remote-logs

# Forward remote admin dashboard to localhost:8080
remote-webadmin:
    @echo "Forwarding remote :8080 → http://localhost:8080  (Ctrl+C to stop)"
    sudo ssh -i {{ ssh_key }} -L 8080:localhost:8080 {{ ssh_host }} -N


# --- Database ---

# Backup SQLite database
db-backup:
    #!/usr/bin/env bash
    ts=$(date +%Y%m%d_%H%M%S)
    cp data/bot_database.db "data/bot_database.db.bak_${ts}"
    echo "Backup: data/bot_database.db.bak_${ts}"

# Open SQLite shell
db-shell:
    sqlite3 data/bot_database.db
