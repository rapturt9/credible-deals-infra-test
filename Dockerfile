# Reproducible container image for running `credible-deals-infra` MCP server inside a GCP AMD SEV-SNP Confidential VM.
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    SOURCE_DATE_EPOCH=1765766400

WORKDIR /app
RUN apt-get update -qq && apt-get install -y --no-install-recommends git git-lfs openssl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md LICENSE ./
COPY credible_deals_infra ./credible_deals_infra
COPY mcp ./mcp
RUN pip install --no-cache-dir .

EXPOSE 8765
ENTRYPOINT ["credible-deals", "mcp", "--transport", "http", "--host", "0.0.0.0", "--port", "8765"]
