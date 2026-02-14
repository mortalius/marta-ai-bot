FROM python:3.11-slim AS base

# uv — fast Python package manager
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

# Node.js is required by claude-agent-sdk (spawns @anthropic-ai/claude-code via npx)
RUN apt-get update && \
    apt-get install -y --no-install-recommends curl && \
    curl -fsSL https://deb.nodesource.com/setup_22.x | bash - && \
    apt-get install -y --no-install-recommends nodejs && \
    apt-get purge -y curl && \
    apt-get autoremove -y && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python deps (cached layer)
COPY requirements.txt .
RUN uv pip install --system --no-cache -r requirements.txt

# Pre-install claude-code npm package so first run doesn't download it
RUN npx -y @anthropic-ai/claude-code --version || true

# Copy application code
COPY main.py .
COPY src/ src/
COPY .env.example .

# Ensure data & logs dirs exist
RUN mkdir -p data logs

EXPOSE 8080

CMD ["python", "-m", "src.main"]
