set dotenv-load
set dotenv-filename := ".env.dev"

set shell := ["bash", "-euo", "pipefail", "-c"]

# Project metadata
project := "mortaibot"

# Registry (override via .env or env vars)
registry := env("DOCKER_REGISTRY", "mortalius")
image    := registry + "/" + project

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
