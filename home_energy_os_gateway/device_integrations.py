"""Provider-neutral device integration layer for Home Energy OS.

Phase 1 is read-only. Manufacturer integrations are discovered through a
customer-owned Home Assistant instance. The adapter normalises telemetry into
stable Home Energy OS metrics; the optimiser must never depend on vendor entity
names. No public route accepts or returns customer device credentials.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import http.client
import json
import os
import re
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Protocol


MAX_HOME_ASSISTANT_RESPONSE_BYTES = 5 * 1024 * 1024


IRISH_DEVICE_CATALOGUE: list[dict[str, Any]] = [
    {"id":"home_assistant","name":"Home Assistant","category":"bridge","brands":["Cross-brand"],"connection":"customer_hosted_api","status":"adapter_ready","monitoring":True,"control":"disabled_in_phase_1"},
    {"id":"tapo_smart_plug","name":"TP-Link Tapo smart plugs","category":"appliance_monitoring","brands":["P110","P115","P110M"],"connection":"home_assistant","status":"supported_via_bridge","monitoring":True,"control":"disabled_in_phase_1"},
    {"id":"ohme","name":"Ohme","category":"ev_charger","brands":["Home Pro","Home","Go","ePod"],"connection":"home_assistant","status":"supported_via_bridge","monitoring":True,"control":"disabled_in_phase_1"},
    {"id":"myenergi","name":"myenergi","category":"ev_solar_hot_water_storage","brands":["zappi","eddi","libbi"],"connection":"home_assistant_or_official_api","status":"planned_validation","monitoring":True,"control":"disabled_in_phase_1"},
    {"id":"easee","name":"Easee","category":"ev_charger","brands":["One","Charge","Up","Max"],"connection":"home_assistant_or_official_api","status":"planned_validation","monitoring":True,"control":"disabled_in_phase_1"},
    {"id":"zaptec","name":"Zaptec","category":"ev_charger","brands":["Go","Go 2","Pro"],"connection":"home_assistant_or_official_api","status":"planned_validation","monitoring":True,"control":"disabled_in_phase_1"},
    {"id":"wallbox","name":"Wallbox","category":"ev_charger","brands":["Pulsar","Commander","Copper","Quasar"],"connection":"home_assistant_or_official_api","status":"planned_validation","monitoring":True,"control":"disabled_in_phase_1"},
    {"id":"hypervolt","name":"Hypervolt","category":"ev_charger","brands":["Home 3","Home 3 Pro"],"connection":"home_assistant_or_official_api","status":"planned_validation","monitoring":True,"control":"disabled_in_phase_1"},
    {"id":"tesla","name":"Tesla","category":"ev_and_storage","brands":["Powerwall","Vehicles"],"connection":"home_assistant_or_official_api","status":"planned_validation","monitoring":True,"control":"disabled_in_phase_1"},
    {"id":"solaredge","name":"SolarEdge","category":"solar_and_battery","brands":["Home","inverters","batteries"],"connection":"home_assistant_or_official_api","status":"supported_via_bridge","monitoring":True,"control":"disabled_in_phase_1"},
    {"id":"enphase","name":"Enphase","category":"solar_and_battery","brands":["IQ System","IQ Battery"],"connection":"home_assistant_or_official_api","status":"planned_validation","monitoring":True,"control":"disabled_in_phase_1"},
    {"id":"huawei","name":"Huawei","category":"solar_and_battery","brands":["SUN2000","LUNA2000"],"connection":"home_assistant_or_official_api","status":"planned_validation","monitoring":True,"control":"disabled_in_phase_1"},
    {"id":"solis","name":"Solis","category":"solar_and_battery","brands":["Hybrid inverters"],"connection":"home_assistant_or_official_api","status":"planned_validation","monitoring":True,"control":"disabled_in_phase_1"},
    {"id":"sungrow","name":"Sungrow","category":"solar_and_battery","brands":["SH hybrid","SBR battery"],"connection":"home_assistant_or_official_api","status":"planned_validation","monitoring":True,"control":"disabled_in_phase_1"},
    {"id":"givenergy","name":"GivEnergy","category":"solar_and_battery","brands":["All-in-One","hybrid inverter"],"connection":"home_assistant_or_official_api","status":"planned_validation","monitoring":True,"control":"disabled_in_phase_1"},
    {"id":"fronius_sma","name":"Fronius / SMA","category":"solar_and_battery","brands":["GEN24","Sunny Boy","Home Storage"],"connection":"home_assistant_or_local_api","status":"planned_validation","monitoring":True,"control":"disabled_in_phase_1"},
    {"id":"daikin","name":"Daikin","category":"heat_pump","brands":["Altherma"],"connection":"home_assistant_or_onecta","status":"planned_validation","monitoring":True,"control":"disabled_in_phase_1"},
    {"id":"mitsubishi","name":"Mitsubishi Electric","category":"heat_pump","brands":["Ecodan"],"connection":"home_assistant_or_melcloud","status":"planned_validation","monitoring":True,"control":"disabled_in_phase_1"},
    {"id":"samsung","name":"Samsung","category":"heat_pump","brands":["EHS"],"connection":"home_assistant_or_smartthings","status":"planned_validation","monitoring":True,"control":"disabled_in_phase_1"},
    {"id":"vaillant","name":"Vaillant","category":"heat_pump","brands":["aroTHERM"],"connection":"home_assistant_or_myvaillant","status":"planned_validation","monitoring":True,"control":"disabled_in_phase_1"},
]

# These are canonical internal metrics. Vendor-specific names are translated
# here, never in the optimiser.
METRIC_UNITS = {
    "grid_import_power_kw":"kW", "grid_export_power_kw":"kW",
    "solar_generation_power_kw":"kW", "battery_soc_pct":"%",
    "battery_charge_power_kw":"kW", "battery_discharge_power_kw":"kW",
    "ev_charger_power_kw":"kW", "heat_pump_power_kw":"kW",
    "indoor_temperature_c":"°C", "hot_water_temperature_c":"°C",
    "ev_charger_state":"state", "heat_pump_state":"state",
    "appliance_power_kw":"kW", "appliance_energy_kwh":"kWh",
}
DOMAIN_TO_CATEGORY = {
    "climate":"heating", "water_heater":"hot_water",
    "device_tracker":"vehicle", "cover":"other",
}
BRAND_ALIASES = {
    "ohme":"Ohme", "myenergi":"myenergi", "zappi":"myenergi",
    "eddi":"myenergi", "libbi":"myenergi", "easee":"Easee",
    "zaptec":"Zaptec", "wallbox":"Wallbox", "hypervolt":"Hypervolt",
    "tesla":"Tesla", "solaredge":"SolarEdge", "enphase":"Enphase",
    "huawei":"Huawei", "sungrow":"Sungrow", "solis":"Solis",
    "givenergy":"GivEnergy", "fronius":"Fronius", "sma":"SMA",
    "daikin":"Daikin", "ecodan":"Mitsubishi Electric",
    "mitsubishi":"Mitsubishi Electric", "samsung":"Samsung",
    "vaillant":"Vaillant", "tapo":"TP-Link", "tp link":"TP-Link", "tplink":"TP-Link",
}


@dataclass
class NormalizedMetric:
    key: str
    value: float | str | bool
    unit: str
    source_entity_id: str
    observed_at: str | None = None
    quality: str = "reported"


@dataclass
class NormalizedDevice:
    provider: str
    device_key: str
    name: str
    category: str
    brand: str | None = None
    model: str | None = None
    entity_ids: list[str] = field(default_factory=list)
    metrics: list[NormalizedMetric] = field(default_factory=list)
    capabilities: list[str] = field(default_factory=list)
    connection_state: str = "online"

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class DeviceAdapter(Protocol):
    provider_id: str

    def discover(self) -> list[NormalizedDevice]:
        ...


def get_device_catalogue() -> dict[str, Any]:
    return {
        "market":"IE",
        "catalogue_version":"2026-12-02",
        "items":IRISH_DEVICE_CATALOGUE,
        "connection_note":"Catalogue entries describe integration targets, not confirmed customer connections or market-share rankings.",
        "phase_1":"Read-only discovery and telemetry normalisation through customer-authorised Home Assistant.",
        "control_safety":"No public device-control endpoint is enabled. Manufacturer control permissions are evaluated separately.",
    }


def _normal_text(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


def _infer_brand(text: str) -> str | None:
    for alias, brand in BRAND_ALIASES.items():
        if re.search(r"\b" + re.escape(alias) + r"\b", text, re.I):
            return brand
    return None


def _numeric_state(state: dict[str, Any]) -> float | None:
    try:
        value = float(state.get("state"))
        return value if value == value and abs(value) != float("inf") else None
    except (TypeError, ValueError):
        return None


def _to_kw(value: float, unit: str) -> float:
    return value / 1000.0 if unit.strip().lower() in {"w", "watt", "watts"} else value


def _metric_for_state(entity_id: str, state: dict[str, Any]) -> NormalizedMetric | None:
    attrs = state.get("attributes") or {}
    text = _normal_text(" ".join([entity_id, str(attrs.get("friendly_name", "")), str(attrs.get("device_class", "")), str(attrs.get("state_class", "")), str(attrs.get("manufacturer", "")), str(attrs.get("model", ""))]))
    value = _numeric_state(state)
    unit = str(attrs.get("unit_of_measurement") or "")
    observed = state.get("last_updated") or state.get("last_changed")
    if value is not None:
        candidates = [
            (r"\b(grid|mains|import)\b.*\b(power|active power)\b|\b(power|active power)\b.*\b(grid|mains|import)\b", "grid_import_power_kw"),
            (r"\b(export|feed.?in)\b.*\b(power)\b|\b(power)\b.*\b(export|feed.?in)\b", "grid_export_power_kw"),
            (r"\b(solar|solaredge|pv|photovoltaic|inverter)\b.*\b(power|production|output|generation)\b|\b(power|production|output|generation)\b.*\b(solar|solaredge|pv|photovoltaic|inverter)\b", "solar_generation_power_kw"),
            (r"\b(battery|storage)\b.*\b(state of charge|soc|charge level)\b|\b(state of charge|soc)\b.*\b(battery|storage)\b", "battery_soc_pct"),
            (r"\b(battery|storage)\b.*\b(charge power|charging power)\b", "battery_charge_power_kw"),
            (r"\b(battery|storage)\b.*\b(discharge power|discharging power)\b", "battery_discharge_power_kw"),
            (r"\b(ev|vehicle|car|charger|zappi|ohme)\b.*\b(power|charging power)\b|\b(power)\b.*\b(ev|vehicle|car|charger|zappi|ohme)\b", "ev_charger_power_kw"),
            (r"\b(heat pump|heatpump|ecodan|altherma)\b.*\b(power|electrical input)\b", "heat_pump_power_kw"),
            (r"\b(indoor|room|inside)\b.*\b(temp|temperature)\b", "indoor_temperature_c"),
            (r"\b(hot water|dhw|cylinder)\b.*\b(temp|temperature)\b", "hot_water_temperature_c"),
        ]
        for pattern, key in candidates:
            if re.search(pattern, text):
                if key == "battery_soc_pct":
                    return NormalizedMetric(key, value, "%", entity_id, observed)
                if key.endswith("_power_kw"):
                    return NormalizedMetric(key, round(_to_kw(value, unit), 5), "kW", entity_id, observed)
                if key.endswith("_temperature_c"):
                    return NormalizedMetric(key, value, "°C", entity_id, observed)
        # Tapo P110/P115 expose generic plug power and cumulative energy sensors.
        # Classify only identifiable smart-plug entities to avoid relabelling unrelated loads.
        smart_plug = bool(re.search(r"\b(tapo|tp link|tplink|p110|p115|smart plug)\b", text)) or (
            "plug" in text and bool(attrs.get("manufacturer"))
        ) or (
            str(attrs.get("device_class") or "").lower() == "energy"
            and any(term in text for term in (
                "lamp", "appliance", "dishwasher", "washing machine",
                "tumble dryer", "dryer", "immersion", "plug",
            ))
        )
        if smart_plug:
            unit_lower = unit.strip().lower()
            if "power" in text and unit_lower in {"w", "watt", "watts", "kw", "kilowatt", "kilowatts"}:
                return NormalizedMetric("appliance_power_kw", round(_to_kw(value, unit), 5), "kW", entity_id, observed)
            if ("energy" in text or str(attrs.get("device_class", "")).lower() == "energy") and unit_lower in {"wh", "kwh"}:
                energy_kwh = value / 1000.0 if unit_lower == "wh" else value
                return NormalizedMetric("appliance_energy_kwh", round(energy_kwh, 6), "kWh", entity_id, observed)
    state_text = str(state.get("state", "")).lower()
    if re.search(r"\b(ev|vehicle|car|charger|zappi|ohme)\b", text) and state_text in {"charging","plugged_in","plugged in","paused","idle","unplugged","complete","completed"}:
        return NormalizedMetric("ev_charger_state", state_text, "state", entity_id, observed)
    if re.search(r"\b(heat pump|heatpump|ecodan|altherma)\b", text) and state_text not in {"unknown","unavailable"}:
        return NormalizedMetric("heat_pump_state", state_text, "state", entity_id, observed)
    return None


class HomeAssistantClient:
    """Read-only Home Assistant REST client using a customer-scoped token."""

    def __init__(self, base_url: str, token: str, timeout: float = 8.0, pinned_addresses: list[str] | None = None):
        parsed = urllib.parse.urlparse((base_url or "").strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("Home Assistant URL must be an absolute HTTP(S) URL.")
        if not token or not token.strip():
            raise ValueError("A Home Assistant access token is required.")
        if parsed.username or parsed.password:
            raise ValueError("Do not put credentials in the Home Assistant URL.")
        self.base_url = base_url.rstrip("/")
        self.token = token.strip()
        self.timeout = timeout
        self.pinned_addresses = list(pinned_addresses or [])

    @classmethod
    def from_environment(cls) -> "HomeAssistantClient":
        return cls(os.getenv("HOME_ASSISTANT_URL", ""), os.getenv("HOME_ASSISTANT_TOKEN", ""))

    def _get(self, path: str) -> Any:
        req = urllib.request.Request(
            self.base_url + path,
            headers={"Authorization":"Bearer " + self.token, "Accept":"application/json"},
            method="GET",
        )
        try:
            if self.pinned_addresses:
                parsed = urllib.parse.urlparse(self.base_url)
                last_error = None
                for address in self.pinned_addresses:
                    class PinnedHTTPSConnection(http.client.HTTPSConnection):
                        def connect(inner_self):
                            raw_socket = socket.create_connection((address, 443), timeout=self.timeout)
                            try:
                                inner_self.sock = inner_self._context.wrap_socket(
                                    raw_socket, server_hostname=parsed.hostname
                                )
                            except Exception:
                                raw_socket.close()
                                raise
                    connection = PinnedHTTPSConnection(parsed.hostname, timeout=self.timeout,
                                                       context=ssl.create_default_context())
                    try:
                        connection.request("GET", path, headers={
                            "Host": parsed.hostname,
                            "Authorization": "Bearer " + self.token,
                            "Accept": "application/json",
                            "Connection": "close",
                        })
                        response = connection.getresponse()
                        raw = response.read(MAX_HOME_ASSISTANT_RESPONSE_BYTES + 1)
                        if len(raw) > MAX_HOME_ASSISTANT_RESPONSE_BYTES:
                            raise RuntimeError("Home Assistant response exceeded the 5 MB safety limit.")
                        if response.status >= 400:
                            raise RuntimeError(f"Home Assistant returned HTTP {response.status}.")
                        return json.loads(raw.decode("utf-8")) if raw else None
                    except (OSError, ssl.SSLError, http.client.HTTPException) as exc:
                        last_error = exc
                    finally:
                        connection.close()
                raise RuntimeError("Home Assistant connection failed.") from last_error
            with urllib.request.urlopen(req, timeout=self.timeout) as response:
                raw = response.read(MAX_HOME_ASSISTANT_RESPONSE_BYTES + 1)
                if len(raw) > MAX_HOME_ASSISTANT_RESPONSE_BYTES:
                    raise RuntimeError("Home Assistant response exceeded the 5 MB safety limit.")
                return json.loads(raw.decode("utf-8")) if raw else None
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"Home Assistant returned HTTP {exc.code}.") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError("Home Assistant connection failed.") from exc

    def get_config(self) -> dict[str, Any]:
        return self._get("/api/config")

    def get_states(self) -> list[dict[str, Any]]:
        result = self._get("/api/states")
        if not isinstance(result, list):
            raise RuntimeError("Home Assistant returned an unexpected states response.")
        return result


class HomeAssistantAdapter:
    provider_id = "home_assistant"

    def __init__(self, client: HomeAssistantClient):
        self.client = client

    def discover(self) -> list[NormalizedDevice]:
        states = self.client.get_states()
        grouped: dict[str, NormalizedDevice] = {}
        for state in states:
            entity_id = str(state.get("entity_id") or "")
            if "." not in entity_id or str(state.get("state", "")).lower() == "unavailable":
                continue
            domain, object_id = entity_id.split(".", 1)
            attrs = state.get("attributes") or {}
            name = str(attrs.get("friendly_name") or object_id.replace("_", " ").title())
            device_text = _normal_text(" ".join([entity_id, name, str(attrs.get("manufacturer", "")), str(attrs.get("model", ""))]))
            metric = _metric_for_state(entity_id, state)
            domain_category = DOMAIN_TO_CATEGORY.get(domain)
            if metric is None and domain_category is None:
                continue
            brand = _infer_brand(device_text)
            category = (
                "ev_charger" if metric and metric.key.startswith("ev_") else
                "solar_and_battery" if metric and metric.key.startswith(("solar_", "battery_", "grid_")) else
                "heat_pump" if metric and metric.key.startswith(("heat_pump_", "indoor_temperature_", "hot_water_")) else
                "appliance" if metric and metric.key.startswith("appliance_") else
                domain_category or "other"
            )
            # Group related entities (e.g. charger power + status) under one physical device.
            stem = _normal_text(name)
            stem = re.sub(r"\b(power|active power|status|state|energy|voltage|current|temperature|soc|battery level|charge level)\b", " ", stem)
            stem = re.sub(r"\s+", " ", stem).strip()
            if brand:
                brand_words = _normal_text(brand)
                remainder = stem.replace(brand_words, "", 1).strip()
                group_name = (brand_words + " " + remainder).strip()
            else:
                group_name = stem or object_id
            key = re.sub(r"[^a-z0-9_]+", "_", group_name.replace(" ", "_")).strip("_")
            device_key = f"{category}_{key}"
            device = grouped.setdefault(device_key, NormalizedDevice(
                provider=self.provider_id,
                device_key=device_key,
                name=name,
                category=category,
                brand=brand,
                model=str(attrs.get("model")) if attrs.get("model") else None,
            ))
            device.entity_ids.append(entity_id)
            if metric:
                device.metrics.append(metric)
            if domain in {"switch","number","select","button","climate","water_heater"}:
                # Advertise observed entity types only; this does not grant control.
                device.capabilities.append("entity:" + domain)
        return list(grouped.values())


def configured_bridge_status() -> dict[str, Any]:
    url = os.getenv("HOME_ASSISTANT_URL", "").strip()
    token = os.getenv("HOME_ASSISTANT_TOKEN", "").strip()
    configured = bool(url and token)
    return {
        "provider":"home_assistant",
        "configured":configured,
        "status":"credentials_configured_not_connection_verified" if configured else "not_configured",
        "base_url_present":bool(url),
        "token_present":bool(token),
        "mode":"read_only",
    }


def build_configured_adapter() -> HomeAssistantAdapter:
    return HomeAssistantAdapter(HomeAssistantClient.from_environment())
