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

# Start PostgreSQL for local development
dev-db-run:
    docker compose up -d postgres
    @echo "Waiting for PostgreSQL healthcheck..."
    @until docker compose ps postgres | grep -q healthy; do sleep 1; done
    @echo "PostgreSQL is ready"

# Show local PostgreSQL status and live logs
dev-db-status-logs:
    docker compose ps postgres
    docker compose logs -f postgres

# Stop local PostgreSQL
dev-db-stop:
    docker compose stop postgres

# Run bot locally (no Docker, requires dev-db)
run-dev:
    uv run python -m src.main

### --- Build & deploy ---

# Generate changelog.json from git tags
generate-changelog:
    uv run python scripts/generate_changelog.py

# Build Docker image (tagged with git sha + latest)
build: generate-changelog
    docker build -t {{ image }}:{{ tag }} -t {{ image }}:latest .

# Push image to registry (build + push)
push: build
    docker push {{ image }}:{{ tag }}
    docker push {{ image }}:latest
    @echo "Pushed {{ image }}:{{ tag }} and {{ image }}:latest to registry"

# Pull latest image from registry
pull:
    docker pull {{ image }}:latest

deploy-railway: push
    @echo "Restart Railway deployment (using latest tag)"
    railway redeploy -y


# # Copy .env.prod and database to remote server
# # deploy-env:
# #     sudo scp -i {{ ssh_key }} .env.prod {{ ssh_host }}:/opt/mortaibot/.env
# #     sudo scp -i {{ ssh_key }} data/bot_database.db {{ ssh_host }}:/opt/mortaibot/data/
# #     @echo "Copied .env.prod and database to remote server"

# # Full deploy: build, push, copy .env and database, restart remote service
# deploy-full: push
#     sudo ssh -i {{ ssh_key }} {{ ssh_host }} "sudo systemctl restart mortaibot"
#     @echo "Deployed {{ image }}:{{ tag }} and restarted service"

# # Copy only .env.prod to remote server (for config updates without redeploying image)
# deploy-env-prod:
#     sudo scp -i {{ ssh_key }} .env.prod {{ ssh_host }}:/opt/mortaibot/.env
#     @echo "Copied .env.prod to remote server"

# # Show remote service status and recent logs
# deploy-status:
#     sudo ssh -i {{ ssh_key }} {{ ssh_host }} "sudo systemctl status mortaibot; echo '---'; sudo journalctl -u mortaibot --no-pager -n 20"

# # Show remote live logs
# remote-logs:
#     sudo ssh -i {{ ssh_key }} {{ ssh_host }} "sudo journalctl -u mortaibot -f"

# remote-restart:
#     sudo ssh -i {{ ssh_key }} {{ ssh_host }} "sudo systemctl restart mortaibot"
#     @echo "Restarted remote service"
#     just remote-logs

# remote-stop:
#     sudo ssh -i {{ ssh_key }} {{ ssh_host }} "sudo systemctl stop mortaibot"
#     @echo "Stopped remote service"

# # Forward remote admin dashboard to localhost:8080
# remote-webadmin:
#     @echo "Forwarding remote :8080 → http://localhost:8080  (Ctrl+C to stop)"
#     sudo ssh -i {{ ssh_key }} -L 8080:localhost:8080 {{ ssh_host }} -N


# --- Database ---

# Initialize schema (first time only)
db-init:
    docker compose exec -T postgres psql -U marta -d marta < src/database/schema.sql
    @echo "Schema initialized"

# Backup PostgreSQL database
db-backup:
    #!/usr/bin/env bash
    ts=$(date +%Y%m%d_%H%M%S)
    docker compose exec postgres pg_dump -U marta marta > "data/backup_${ts}.sql"
    echo "Backup: data/backup_${ts}.sql"

# Open PostgreSQL shell
db-shell:
    docker compose exec postgres psql -U marta -d marta
