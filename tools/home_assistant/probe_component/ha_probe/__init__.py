"""Test-only integration: runs a scripted scenario against a booted Home Assistant.

Loaded by tools/home_assistant/ha_probe.py, never deployed. It stands in for the light
platform (recording every light.turn_on/turn_off call and simulating the light's state),
plays the steps in /config/probe_scenario.json, writes /config/probe_result.json and stops
Home Assistant. A light whose state carries the attribute `probe_unreachable: true` raises
HomeAssistantError on turn_on, as the Elgato integration does when a light is offline.
`automation_triggered` events are counted per segment. A `{"disable": entity_id}` step
disables a registry entity so its state can be set directly without the real entity
overwriting it.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

DOMAIN = "ha_probe"


def _plain(value):
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return value


async def async_setup(hass, config):
    config_dir = Path(hass.config.config_dir)
    scenario = json.loads((config_dir / "probe_scenario.json").read_text())
    segments: dict[str, list[dict]] = {}
    triggers: dict[str, int] = {}
    current: list[dict] = []
    current_name = None

    def entity_ids(call):
        ids = call.data.get("entity_id", [])
        return [ids] if isinstance(ids, str) else list(ids)

    async def turn_on(call):
        data = {key: _plain(value) for key, value in call.data.items()}
        data["entity_id"] = entity_ids(call)
        current.append({"domain": "light", "service": "turn_on", "data": data})
        for entity_id in data["entity_id"]:
            old = hass.states.get(entity_id)
            attributes = dict(old.attributes) if old else {}
            if attributes.get("probe_unreachable"):
                raise HomeAssistantError(f"probe: {entity_id} is unreachable")
            if "brightness_pct" in data:
                attributes["brightness"] = round(float(data["brightness_pct"]) * 255 / 100)
            hass.states.async_set(entity_id, "on", attributes)

    async def turn_off(call):
        data = {key: _plain(value) for key, value in call.data.items()}
        data["entity_id"] = entity_ids(call)
        current.append({"domain": "light", "service": "turn_off", "data": data})
        for entity_id in data["entity_id"]:
            old = hass.states.get(entity_id)
            hass.states.async_set(entity_id, "off", dict(old.attributes) if old else {})

    hass.services.async_register("light", "turn_on", turn_on)
    hass.services.async_register("light", "turn_off", turn_off)

    def count_trigger(_event):
        if current_name is not None:
            triggers[current_name] = triggers.get(current_name, 0) + 1

    hass.bus.async_listen("automation_triggered", count_trigger)

    async def run(_event):
        nonlocal current, current_name
        try:
            for segment in scenario.get("segments", []):
                current_name = segment["name"]
                triggers.setdefault(current_name, 0)
                current = segments.setdefault(current_name, [])
                for step in segment["steps"]:
                    if "set" in step:
                        hass.states.async_set(step["set"], step["state"], step.get("attributes", {}))
                    elif "call" in step:
                        domain, service = step["call"].split(".", 1)
                        await hass.services.async_call(domain, service, step.get("data", {}), blocking=True)
                    elif "disable" in step:
                        # Take a real entity out so the scenario can set its state directly.
                        er.async_get(hass).async_update_entity(
                            step["disable"], disabled_by=er.RegistryEntryDisabler.USER
                        )
                        await asyncio.sleep(0.5)
                    elif "wait" in step:
                        await asyncio.sleep(float(step["wait"]))
                    await asyncio.sleep(0.2)
                await asyncio.sleep(1)
            current = []
            current_name = None
            await asyncio.sleep(float(scenario.get("settle", 1)))
            states = {
                state.entity_id: {"state": state.state, "attributes": dict(state.attributes)}
                for state in hass.states.async_all()
            }
            result = {"segments": segments, "triggers": triggers, "states": states}
        except Exception as exc:  # noqa: BLE001 - reported to the host side as a failure
            result = {"exception": repr(exc)}
        (config_dir / "probe_result.json").write_text(json.dumps(result, default=str))
        hass.async_create_task(hass.async_stop())

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, run)
    return True
