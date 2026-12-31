#!/usr/bin/with-contenv bashio
set -e
export HOME_ASSISTANT_URL="http://supervisor/core"
export HOME_ASSISTANT_TOKEN="${SUPERVISOR_TOKEN}"
export HEOS_INGEST_URL="$(bashio::config 'ingest_url')"
export HEOS_GATEWAY_ID="$(bashio::config 'gateway_id')"
export HEOS_GATEWAY_TOKEN="$(bashio::config 'gateway_token')"
if [ -z "$SUPERVISOR_TOKEN" ]; then
  bashio::log.fatal "Supervisor token is unavailable; this add-on must run under Home Assistant Supervisor."
  exit 1
fi
if [ -z "$HEOS_GATEWAY_ID" ] || [ -z "$HEOS_GATEWAY_TOKEN" ]; then
  bashio::log.fatal "Pair the gateway in Home Energy OS and enter its gateway ID and one-time token in this add-on configuration."
  exit 1
fi
exec python3 /app/gateway_agent.py
