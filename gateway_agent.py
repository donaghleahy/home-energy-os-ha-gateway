"""Home Energy OS read-only Home Assistant gateway agent.

Runs on the customer's LAN. It initiates all connections outbound:
  Home Assistant WebSocket (local) -> HTTPS telemetry ingest (cloud).
No Home Assistant service calls or device writes are implemented.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import logging
import ipaddress
import math
import os
from typing import Any
from urllib.parse import urlparse
from urllib.request import Request, urlopen

import websockets

from gateway_device_registry import apply_entity_device_metadata

LOG = logging.getLogger("home_energy_os.gateway")
MAX_BATCH = 100


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalise_state(state: dict[str, Any],
                     device_metadata: dict[str, str] | None = None) -> dict[str, Any] | None:
    entity_id = str(state.get("entity_id") or "")
    if "." not in entity_id:
        return None
    attrs = dict(state.get("attributes") or {})
    # Home Assistant state snapshots often omit manufacturer/model. Enrich
    # from the read-only device registry before metric classification so
    # generic entity names such as "Current consumption" can be identified.
    for key in ("device_name", "manufacturer", "model", "integration_platform"):
        value = (device_metadata or {}).get(key)
        if isinstance(value, str) and value.strip():
            attrs.setdefault(key, value.strip()[:120])
    safe_attrs = {}
    for key in ("friendly_name", "unit_of_measurement", "device_class", "state_class",
                "manufacturer", "model", "supported_features", "min", "max", "step"):
        value = attrs.get(key)
        if isinstance(value, (str, int, float, bool)):
            if isinstance(value, float) and not math.isfinite(value):
                continue
            safe_attrs[key] = value if not isinstance(value, str) else value[:160]
    entity = {
        "entity_id": entity_id,
        "state": str(state.get("state", ""))[:256],
        "attributes": safe_attrs,
        "observed_at": state.get("last_updated") or state.get("last_changed") or _utc_now(),
        "metrics": [],
    }
    metric = None
    try:
        from device_integrations import _metric_for_state
        metric_state = dict(state)
        metric_state["attributes"] = attrs
        metric = _metric_for_state(entity_id, metric_state)
        if metric is not None:
            entity["metrics"] = [{
                "key": metric.key, "value": metric.value, "unit": metric.unit,
                "source_entity_id": metric.source_entity_id,
                "observed_at": metric.observed_at, "quality": metric.quality,
            }]
    except Exception:
        # Continue with name-based energy filtering if a metric mapper is unavailable.
        pass
    hints = ("energy", "power", "solar", "photovoltaic", "inverter", "battery",
             "grid", "mains", "import", "export", "ev_", "_ev", "electric vehicle", "vehicle", "charger",
             "zappi", "ohme", "easee", "zaptec", "wallbox", "heat_pump",
             "heatpump", "altherma", "ecodan", "heating", "thermostat",
             "hot_water", "dhw", "cylinder", "immersion", "dishwasher",
             "washing_machine", "tumble_dryer", "dryer", "temperature")
    haystack = (entity_id + " " + str(attrs.get("friendly_name") or "")).lower()
    if metric is None and not any(hint in haystack for hint in hints):
        return None
    return entity


def post_telemetry(ingest_url: str, token: str, gateway_id: str,
                   entities: list[dict[str, Any]]) -> dict[str, Any]:
    payload = json.dumps({
        "gateway_id": gateway_id,
        "sent_at": _utc_now(),
        "entities": entities[:MAX_BATCH],
        "mode": "read_only",
    }).encode("utf-8")
    request = Request(
        ingest_url,
        data=payload,
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json",
                 "User-Agent": "HomeEnergyOS-Gateway/0.1"},
        method="POST",
    )
    with urlopen(request, timeout=15) as response:
        return json.loads(response.read().decode("utf-8"))


class HomeAssistantGateway:
    def __init__(self, ha_url: str, ha_token: str, ingest_url: str,
                 gateway_token: str, gateway_id: str):
        self.ws_url = ha_url.rstrip("/").replace("https://", "wss://").replace("http://", "ws://") + "/api/websocket"
        self.ha_token = ha_token
        self.ingest_url = ingest_url
        self.gateway_token = gateway_token
        self.gateway_id = gateway_id
        self.command_id = 1

    def _next_id(self) -> int:
        value = self.command_id
        self.command_id += 1
        return value

    async def _send(self, ws, message: dict[str, Any]) -> None:
        await ws.send(json.dumps(message))

    async def _await_result(self, ws, command_id: int) -> dict[str, Any]:
        while True:
            message = json.loads(await asyncio.wait_for(ws.recv(), timeout=30))
            if isinstance(message, list):
                continue
            if message.get("id") == command_id and message.get("type") == "result":
                if not message.get("success", False):
                    raise RuntimeError("Home Assistant rejected a read-only subscription command.")
                return message
            if message.get("type") == "auth_invalid":
                raise PermissionError("Home Assistant rejected the gateway credentials.")

    async def _read_device_registry(self, ws) -> dict[str, dict[str, str]]:
        """Read HA device/entity registries; gracefully fall back if unavailable."""
        try:
            device_id = self._next_id()
            await self._send(ws, {"id": device_id, "type": "config/device_registry/list"})
            device_result = await self._await_result(ws, device_id)
            entity_id = self._next_id()
            await self._send(ws, {"id": entity_id, "type": "config/entity_registry/list"})
            entity_result = await self._await_result(ws, entity_id)
            from gateway_device_registry import build_entity_device_metadata
            devices = device_result.get("result") or []
            entities = entity_result.get("result") or []
            if not isinstance(devices, list) or not isinstance(entities, list):
                return {}
            metadata = build_entity_device_metadata(entities, devices)
            LOG.info("Home Assistant device registry mapped %s energy entity candidates", len(metadata))
            return metadata
        except Exception as exc:
            LOG.info("Home Assistant device registry unavailable (%s); continuing with entity-level inventory",
                     type(exc).__name__)
            return {}

    async def run_once(self) -> None:
        async with websockets.connect(self.ws_url, open_timeout=15, ping_interval=20,
                                      ping_timeout=20, max_size=8 * 1024 * 1024) as ws:
            greeting = json.loads(await asyncio.wait_for(ws.recv(), timeout=15))
            if greeting.get("type") != "auth_required":
                raise RuntimeError("Unexpected Home Assistant WebSocket handshake.")
            await self._send(ws, {"type": "auth", "access_token": self.ha_token})
            auth = json.loads(await asyncio.wait_for(ws.recv(), timeout=15))
            if auth.get("type") != "auth_ok":
                raise PermissionError("Home Assistant authentication failed.")

            # Registry APIs are read-only. If unavailable, telemetry still works at entity level.
            device_metadata = await self._read_device_registry(ws)

            # Initial state snapshot; get_states is read-only.
            snapshot_id = self._next_id()
            await self._send(ws, {"id": snapshot_id, "type": "get_states"})
            snapshot = await self._await_result(ws, snapshot_id)
            initial_states = snapshot.get("result") or []
            batch = [apply_entity_device_metadata(item, device_metadata)
                     for state in initial_states if (item := _normalise_state(state, device_metadata.get(str(state.get("entity_id") or ""), {})))]
            for start in range(0, len(batch), MAX_BATCH):
                result = await asyncio.to_thread(
                    post_telemetry, self.ingest_url, self.gateway_token,
                    self.gateway_id, batch[start:start + MAX_BATCH])
                LOG.info("Initial telemetry accepted: %s entities", result.get("accepted_entities", 0))

            # Subscribe only to state_changed; no service/action commands are sent.
            subscription_id = self._next_id()
            await self._send(ws, {"id": subscription_id, "type": "subscribe_events",
                                  "event_type": "state_changed"})
            await self._await_result(ws, subscription_id)
            pending: dict[str, dict[str, Any]] = {}
            last_flush = asyncio.get_running_loop().time()
            while True:
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=5)
                except asyncio.TimeoutError:
                    raw = None
                if raw:
                    message = json.loads(raw)
                    if message.get("type") == "event" and message.get("id") == subscription_id:
                        event = message.get("event") or {}
                        data = event.get("data") or {}
                        state = data.get("new_state")
                        if isinstance(state, dict):
                            entity = _normalise_state(state, device_metadata.get(str(state.get("entity_id") or ""), {}))
                            if entity:
                                pending[entity["entity_id"]] = apply_entity_device_metadata(entity, device_metadata)
                now = asyncio.get_running_loop().time()
                if pending and (len(pending) >= MAX_BATCH or now - last_flush >= 5):
                    batch = list(pending.values())[:MAX_BATCH]
                    pending.clear()
                    result = await asyncio.to_thread(
                        post_telemetry, self.ingest_url, self.gateway_token,
                        self.gateway_id, batch)
                    LOG.info("Telemetry accepted: %s entities", result.get("accepted_entities", 0))
                    last_flush = now
                elif not pending and now - last_flush >= 60:
                    # Keep last_seen_at fresh even when the home is electrically idle.
                    result = await asyncio.to_thread(
                        post_telemetry, self.ingest_url, self.gateway_token,
                        self.gateway_id, [])
                    LOG.debug("Gateway heartbeat acknowledged: %s", result.get("gateway_status"))
                    last_flush = now


async def main() -> None:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
    required = ("HOME_ASSISTANT_URL", "HOME_ASSISTANT_TOKEN", "HEOS_INGEST_URL",
                "HEOS_GATEWAY_TOKEN", "HEOS_GATEWAY_ID")
    missing = [key for key in required if not os.getenv(key)]
    if missing:
        raise SystemExit("Missing required environment variables: " + ", ".join(missing))
    ingest_url = urlparse(os.environ["HEOS_INGEST_URL"])
    if ingest_url.scheme != "https" or not ingest_url.netloc:
        raise SystemExit("HEOS_INGEST_URL must use HTTPS.")
    ha_url = urlparse(os.environ["HOME_ASSISTANT_URL"])
    if ha_url.scheme not in {"http", "https"} or not ha_url.hostname:
        raise SystemExit("HOME_ASSISTANT_URL must be an HTTP(S) Home Assistant URL.")
    if ha_url.scheme == "http":
        host = ha_url.hostname.lower()
        local_http = host in {"localhost", "homeassistant", "supervisor"} or host.endswith((".local", ".lan", ".internal"))
        try:
            address = ipaddress.ip_address(host)
            local_http = local_http or address.is_private or address.is_loopback
        except ValueError:
            pass
        if not local_http:
            raise SystemExit("Use HTTPS for remote Home Assistant URLs; plain HTTP is allowed only on a local network.")
    agent = HomeAssistantGateway(*(os.environ[key] for key in required))
    delay = 2
    while True:
        try:
            LOG.info("Connecting to Home Assistant using read-only telemetry mode")
            await agent.run_once()
            delay = 2
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            LOG.warning("Gateway connection interrupted (%s); retrying in %ss", type(exc).__name__, delay)
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
