ARG PYTHON_IMAGE=python:3.12-slim-bookworm
FROM ${PYTHON_IMAGE}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app/services/phone-relay
WORKDIR /app
COPY services/phone-relay/requirements.lock /tmp/requirements.lock
RUN python -m pip install --no-cache-dir -r /tmp/requirements.lock && rm /tmp/requirements.lock
COPY contracts/phone-executor/v1 /app/contracts/phone-executor/v1
COPY services/phone-relay/monica_relay /app/services/phone-relay/monica_relay
COPY integrations/phone-executor/SKILL.md /app/integrations/phone-executor/SKILL.md
COPY integrations/phone-executor/requirements.lock /app/integrations/phone-executor/requirements.lock
COPY integrations/phone-executor/scripts /app/integrations/phone-executor/scripts
COPY integrations/phone-executor/references /app/integrations/phone-executor/references
# Runner staging uses umask 077. Only public code/contracts live in /app;
# preserve root ownership while allowing the runtime UID to read/traverse.
RUN chmod -R a+rX /app
USER 10001:10001
ENTRYPOINT ["python", "-m", "monica_relay", "--config", "/run/monica/config.json"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8780"]
