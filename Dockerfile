FROM node:24-bookworm-slim

ARG CODEX_CLI_VERSION=0.134.0

RUN apt-get update \
  && apt-get install -y --no-install-recommends \
    ca-certificates \
    git \
    python3 \
    python3-pip \
    python3-venv \
  && rm -rf /var/lib/apt/lists/*

RUN npm install -g @openai/codex@${CODEX_CLI_VERSION}

WORKDIR /app
COPY pyproject.toml README.md ./
COPY codex_a2a_adapter ./codex_a2a_adapter

RUN python3 -m venv /opt/codex-a2a \
  && /opt/codex-a2a/bin/pip install --no-cache-dir --upgrade pip \
  && /opt/codex-a2a/bin/pip install --no-cache-dir .

ENV PATH="/opt/codex-a2a/bin:${PATH}" \
    CODEX_A2A_HOST="0.0.0.0" \
    CODEX_A2A_PORT="8010" \
    CODEX_A2A_DEFAULT_CWD="/workspace" \
    CODEX_A2A_ALLOWED_ROOTS="/workspace" \
    CODEX_A2A_MAX_CONCURRENCY="2" \
    CODEX_A2A_ARTIFACT_MODE="compact"

RUN mkdir -p /workspace

EXPOSE 8010
CMD ["python", "-m", "codex_a2a_adapter.server"]
