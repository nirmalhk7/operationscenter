FROM python:3.13-slim-trixie

ARG CODEX_VERSION=0.177.4
WORKDIR /opt/john-doe
ENV PLAYWRIGHT_BROWSERS_PATH=/opt/playwright \
    PYTHONDONTWRITEBYTECODE=1

COPY agents/john-doe/requirements.txt .
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl libatomic1 npm \
 && python -m pip install --no-cache-dir -r requirements.txt \
 && python -m playwright install --with-deps --only-shell chromium \
 && npm install --global --no-audit --no-fund "@openai/codex@${CODEX_VERSION}" \
 && npm cache clean --force \
 && rm -rf /var/lib/apt/lists/*

COPY --chmod=0644 agents/john-doe/agent.py agents/john-doe/agent_worker.py agents/john-doe/browser.py agents/john-doe/slack_agent.py ./
RUN groupadd --gid 1000 agent && useradd --uid 1000 --gid 1000 --create-home agent
USER agent
ENV HOME=/home/agent
CMD ["python", "slack_agent.py"]
