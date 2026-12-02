# Build this separately when deploying a Codex Bot runtime. The Relay image
# deliberately does not receive a Codex login or a desktop credential bundle.
FROM node:24-bookworm-slim
ARG CODEX_VERSION
RUN test -n "$CODEX_VERSION" && npm install --global "@openai/codex@$CODEX_VERSION" \
    && apt-get update && apt-get install -y --no-install-recommends python3 python3-venv \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY services/phone-relay/requirements.lock /tmp/requirements.lock
RUN python3 -m venv /venv && /venv/bin/python -m pip install --no-cache-dir -r /tmp/requirements.lock \
    && rm /tmp/requirements.lock && useradd --create-home --uid 10002 bot
COPY services/codex-bot/monica_codex_bot.py /app/services/codex-bot/monica_codex_bot.py
COPY services/codex-bot/relay_bot.py /app/services/codex-bot/relay_bot.py
COPY integrations/phone-executor/scripts/phone.py /app/integrations/phone-executor/scripts/phone.py
COPY integrations/phone-executor/scripts/rsa_auth.py /app/integrations/phone-executor/scripts/rsa_auth.py
COPY services/visual-agent/monica_visual/__init__.py /app/services/visual-agent/monica_visual/__init__.py
COPY services/visual-agent/monica_visual/codex_backend.py /app/services/visual-agent/monica_visual/codex_backend.py
ENV CODEX_HOME=/home/bot/.codex
USER 10002:10002
ENTRYPOINT ["/venv/bin/python","/app/services/codex-bot/monica_codex_bot.py"]
CMD ["--config","/run/monica-bot/config.json","--host","0.0.0.0","--port","8795"]
