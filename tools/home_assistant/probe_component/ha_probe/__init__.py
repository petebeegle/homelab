"""Test-only integration: runs a scripted scenario against a booted Home Assistant.

Loaded by tools/home_assistant/ha_probe.py, never deployed. It stands in for the light
platform (recording every light.turn_on/turn_off call and simulating the light's state),
plays the steps in /config/probe_scenario.json, writes /config/probe_result.json and stops
Home Assistant.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from homeassistant.const import EVENT_HOMEASSISTANT_STARTED

DOMAIN = "ha_probe"


def _plain(value):
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return value


async def async_setup(hass, config):
    config_dir = Path(hass.config.config_dir)
    scenario = json.loads((config_dir / "probe_scenario.json").read_text())
    segments: dict[str, list[dict]] = {}
    current: list[dict] = []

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

    async def run(_event):
        nonlocal current
        try:
            for segment in scenario.get("segments", []):
                current = segments.setdefault(segment["name"], [])
                for step in segment["steps"]:
                    if "set" in step:
                        hass.states.async_set(step["set"], step["state"], step.get("attributes", {}))
                    elif "call" in step:
                        domain, service = step["call"].split(".", 1)
                        await hass.services.async_call(domain, service, step.get("data", {}), blocking=True)
                    elif "wait" in step:
                        await asyncio.sleep(float(step["wait"]))
                    await asyncio.sleep(0.2)
                await asyncio.sleep(1)
            current = []
            await asyncio.sleep(float(scenario.get("settle", 1)))
            states = {
                state.entity_id: {"state": state.state, "attributes": dict(state.attributes)}
                for state in hass.states.async_all()
            }
            result = {"segments": segments, "states": states}
        except Exception as exc:  # noqa: BLE001 - reported to the host side as a failure
            result = {"exception": repr(exc)}
        (config_dir / "probe_result.json").write_text(json.dumps(result, default=str))
        hass.async_create_task(hass.async_stop())

    hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, run)
    return True
