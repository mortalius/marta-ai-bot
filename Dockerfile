FROM python:3.11-slim

# uv - fast Python package manager
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app

# Install Python deps (cached layer)
COPY requirements.txt .
RUN uv pip install --system --no-cache -r requirements.txt

# Copy application code
COPY src/ src/

# Ensure data & logs dirs exist
RUN mkdir -p data logs

EXPOSE 8080

CMD ["python", "-m", "src.main"]
