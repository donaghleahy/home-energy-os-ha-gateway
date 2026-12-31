"""Read-only mapping of Home Assistant registry records to entity metadata."""
from __future__ import annotations

from typing import Any


def build_entity_device_metadata(
    entity_registry: list[dict[str, Any]],
    device_registry: list[dict[str, Any]],
) -> dict[str, dict[str, str]]:
    """Map entity IDs to non-secret device labels; omit identifiers and connections."""
    devices = {
        str(item.get("id")): item
        for item in device_registry
        if isinstance(item, dict) and item.get("id")
    }
    mapped: dict[str, dict[str, str]] = {}
    for entity in entity_registry:
        if not isinstance(entity, dict):
            continue
        entity_id = entity.get("entity_id")
        device_id = entity.get("device_id")
        device = devices.get(str(device_id)) if device_id else None
        if not isinstance(entity_id, str) or "." not in entity_id or not device:
            continue
        metadata = {}
        for key, value in (
            ("device_name", device.get("name_by_user") or device.get("name")),
            ("manufacturer", device.get("manufacturer")),
            ("model", device.get("model")),
            ("integration_platform", entity.get("platform")),
        ):
            if isinstance(value, str) and value.strip():
                metadata[key] = value.strip()[:120]
        if metadata:
            mapped[entity_id] = metadata
    return mapped


def apply_entity_device_metadata(
    state: dict[str, Any],
    metadata_by_entity: dict[str, dict[str, str]],
) -> dict[str, Any]:
    """Enrich a normalised state without exposing registry IDs or device identifiers."""
    result = dict(state)
    entity_id = str(result.get("entity_id") or "")
    metadata = metadata_by_entity.get(entity_id, {})
    attributes = dict(result.get("attributes") or {})
    for key in ("device_name", "manufacturer", "model", "integration_platform"):
        if metadata.get(key):
            attributes[key] = metadata[key]
    result["attributes"] = attributes
    result["device_identity_level"] = "home_assistant_device_registry" if metadata.get("device_name") else "entity_only"
    return result
