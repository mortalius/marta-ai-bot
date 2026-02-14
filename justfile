set dotenv-load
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

# --- Local development ---

# Run bot locally (no Docker)
run:
    uv run python -m src.main

# Sync dependencies
sync:
    uv sync

# Add a dependency
add *packages:
    uv add {{ packages }}

# Lint with ruff
lint:
    uv run ruff check src/

# Format with black
fmt:
    uv run black src/

# Run tests
test *args:
    uv run pytest {{ args }}

# --- Docker ---

# Build Docker image (tagged with git sha + latest)
build:
    docker build -t {{ image }}:{{ tag }} -t {{ image }}:latest .

# Run container (foreground, for debugging)
up:
    docker compose up --build

# Run container in background
upd:
    docker compose up --build -d

# Stop container
down:
    docker compose down

# Restart container
restart:
    docker compose restart

# Show live logs
logs *args:
    docker compose logs -f {{ args }}

# Open shell inside running container
shell:
    docker exec -it {{ project }} bash

# Show container status
status:
    docker compose ps

# Remove image and all stopped containers
clean:
    docker compose down --rmi local --volumes --remove-orphans 2>/dev/null || true
    docker image rm {{ image }}:latest {{ image }}:{{ tag }} 2>/dev/null || true

# --- Registry ---

# Push image to registry (build + push)
push: build
    docker push {{ image }}:{{ tag }}
    docker push {{ image }}:latest

# Pull latest image from registry
pull:
    docker pull {{ image }}:latest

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
