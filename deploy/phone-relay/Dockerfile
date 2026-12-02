ARG PYTHON_IMAGE=python:3.12-slim-bookworm
FROM ${PYTHON_IMAGE}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app/services/phone-relay
WORKDIR /app
COPY services/phone-relay/requirements.lock /tmp/requirements.lock
RUN python -m pip install --no-cache-dir -r /tmp/requirements.lock && rm /tmp/requirements.lock
COPY contracts/phone-executor/v1 /app/contracts/phone-executor/v1
COPY services/phone-relay/monica_relay /app/services/phone-relay/monica_relay
COPY services/phone-relay/requirements.lock /app/services/phone-relay/requirements.lock
COPY integrations/phone-executor/SKILL.md /app/integrations/phone-executor/SKILL.md
COPY integrations/phone-executor/requirements.lock /app/integrations/phone-executor/requirements.lock
COPY integrations/phone-executor/scripts /app/integrations/phone-executor/scripts
COPY integrations/phone-executor/references /app/integrations/phone-executor/references
COPY services/codex-bot/relay_bot.py services/codex-bot/monica_codex_bot.py services/codex-bot/README.md /app/services/codex-bot/
COPY services/visual-agent/monica_visual/__init__.py services/visual-agent/monica_visual/codex_backend.py /app/services/visual-agent/monica_visual/
# Runner staging uses umask 077. Only public code/contracts live in /app;
# preserve root ownership while allowing the runtime UID to read/traverse.
RUN chmod -R a+rX /app
USER 10001:10001
ENTRYPOINT ["python", "-m", "monica_relay", "--config", "/run/monica/config.json"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8780"]
