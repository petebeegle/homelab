"""Behavior tests for the desk face light package (kubernetes/apps/home-assistant/base/config/packages/code_first.yaml).

Boots the pinned Home Assistant image with the real package; see docs/runbooks/home-assistant.md.
Tuning used throughout: dark 50 lx, bright 1050 lx, min 10 %, max 60 %, camera ratio 50 %, so
ambient = round(60 - 50 * clamp((lux - 50) / 1000, 0, 1)) and camera = round(ambient / 2).

The Elgato integration ignores `transition`, so the package fades itself: a lux-driven change
is sent as 5 interpolated steps about 1 s apart; a light switching on, the switch turning on or
a slider moving jumps straight to the target in one call.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ha_probe  # noqa: E402

PACKAGE = ha_probe.REPO_ROOT / "kubernetes/apps/home-assistant/base/config/packages/code_first.yaml"
AMBIENT = "light.elgato_key_light_air_ambient"
CAMERA = "light.elgato_key_light_air_camera"
SMOOTHED = "sensor.desk_face_light_ambient_lux"
RAW = "sensor.office_desk_illuminance"
SWITCH = "input_boolean.desk_face_light_auto"
TUNING = {"dark_lux": 50, "bright_lux": 1050, "min_pct": 10, "max_pct": 60, "camera_ratio": 50}
FADE = {"wait": 6}


def number(name, value):
    return {"call": "input_number.set_value", "data": {"entity_id": f"input_number.desk_face_light_{name}", "value": value}}


def switch(on):
    return {"call": f"input_boolean.turn_{'on' if on else 'off'}", "data": {"entity_id": SWITCH}}


def lux(value, entity=SMOOTHED, **attributes):
    return {"set": entity, "state": str(value), "attributes": {"unit_of_measurement": "lx", **attributes}}


def light(entity, state, brightness=0, **attributes):
    return {"set": entity, "state": state, "attributes": {"brightness": brightness, **attributes}}


def setup_steps():
    return [light(AMBIENT, "on"), light(CAMERA, "on"), *(number(k, v) for k, v in TUNING.items()), switch(True)]


# Boots that set the smoothed sensor directly take the real statistics entity out first;
# otherwise it overwrites the test's value with `unavailable` on every 10 s resample.
DIRECT_LUX = {"disable": SMOOTHED}


def call(entity, pct):
    return {"domain": "light", "service": "turn_on", "data": {"entity_id": [entity], "brightness_pct": pct}}


def pcts(calls, entity):
    return [c["data"]["brightness_pct"] for c in calls if c["data"]["entity_id"] == [entity]]


def last_pct(calls, entity):
    found = pcts(calls, entity)
    return found[-1] if found else None


def run(segments, **kwargs):
    return ha_probe.run_probe({"code_first.yaml": PACKAGE.read_text()}, segments, **kwargs)


class DeskFaceLightTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = run(
            [
                {"name": "setup", "steps": [DIRECT_LUX, *setup_steps()]},
                {"name": "midpoint", "steps": [lux(450), FADE]},
                {"name": "attribute_only", "steps": [lux(450, age_coverage_ratio=0.5)]},
                {"name": "deadband", "steps": [lux(470)]},
                {"name": "clamp_dark", "steps": [lux(0), FADE]},
                {"name": "clamp_bright", "steps": [lux(5000), FADE]},
                {"name": "ratio_clamp", "steps": [number("camera_ratio", 200), lux(0), FADE]},
                {"name": "reset_ratio", "steps": [number("camera_ratio", 50)]},
                {"name": "only_on", "steps": [light(CAMERA, "off", 76), lux(250), FADE]},
                {"name": "light_on", "steps": [lux(250), light(CAMERA, "on", 76)]},
                {"name": "back_from_unavailable", "steps": [lux(250), light(CAMERA, "unavailable", 0), light(CAMERA, "on", 76)]},
                {"name": "switch_off", "steps": [switch(False), lux(890)]},
                {"name": "switch_on", "steps": [lux(890), switch(True)]},
                {"name": "unavailable", "steps": [lux("unavailable"), lux("unknown")]},
                {"name": "invalid_equal", "steps": [number("bright_lux", 50), lux(300)]},
                {"name": "restore_bright", "steps": [number("bright_lux", 1050)]},
                {"name": "invalid_minmax", "steps": [number("min_pct", 70), lux(600)]},
                {"name": "restore_min", "steps": [number("min_pct", 10)]},
            ]
        )
        cls.segments = cls.result["segments"]

    def test_package_loads_cleanly(self):
        self.assertEqual(self.result["errors"], [])

    def test_large_change_fades_in_five_steps(self):
        self.assertEqual(pcts(self.segments["midpoint"], AMBIENT), [8, 16, 24, 32, 40])
        self.assertEqual(pcts(self.segments["midpoint"], CAMERA), [4, 8, 12, 16, 20])

    def test_attribute_only_change_does_not_run(self):
        self.assertEqual(self.result["triggers"]["attribute_only"], 0)
        self.assertEqual(self.segments["attribute_only"], [])

    def test_deadband(self):
        self.assertEqual(self.segments["deadband"], [])

    def test_clamps(self):
        self.assertEqual(pcts(self.segments["clamp_dark"], AMBIENT), [44, 48, 52, 56, 60])
        self.assertEqual(last_pct(self.segments["clamp_dark"], CAMERA), 30)
        self.assertEqual(last_pct(self.segments["clamp_bright"], AMBIENT), 10)
        self.assertEqual(last_pct(self.segments["clamp_bright"], CAMERA), 5)
        self.assertEqual(last_pct(self.segments["ratio_clamp"], AMBIENT), 60)
        self.assertEqual(last_pct(self.segments["ratio_clamp"], CAMERA), 100)

    def test_only_lights_that_are_on(self):
        self.assertEqual(pcts(self.segments["only_on"], CAMERA), [])
        self.assertEqual(last_pct(self.segments["only_on"], AMBIENT), 50)

    def test_light_switched_on_jumps_to_target(self):
        self.assertEqual(self.segments["light_on"], [call(CAMERA, 25)])

    def test_light_back_from_unavailable_gets_target(self):
        self.assertEqual(self.segments["back_from_unavailable"], [call(CAMERA, 25)])

    def test_switch_off_does_nothing(self):
        self.assertEqual(self.segments["switch_off"], [])

    def test_switch_on_jumps_to_target(self):
        self.assertCountEqual(self.segments["switch_on"], [call(AMBIENT, 18), call(CAMERA, 9)])

    def test_unavailable_lux_does_nothing(self):
        self.assertEqual(self.segments["unavailable"], [])

    def test_invalid_tuning_does_nothing(self):
        self.assertEqual(self.segments["invalid_equal"], [])
        self.assertEqual(self.segments["invalid_minmax"], [])

    def test_only_brightness_is_sent(self):
        for name, calls in self.segments.items():
            for c in calls:
                self.assertEqual(c["service"], "turn_on", (name, c))
                self.assertEqual(set(c["data"]), {"entity_id", "brightness_pct"}, (name, c))


class UnreachableLightTest(unittest.TestCase):
    def test_unreachable_light_does_not_block_the_other(self):
        result = run(
            [
                {"name": "setup", "steps": [DIRECT_LUX, *setup_steps(), light(AMBIENT, "on", 0, probe_unreachable=True)]},
                {"name": "change", "steps": [lux(450), FADE]},
            ]
        )
        self.assertEqual(last_pct(result["segments"]["change"], CAMERA), 20)


class RawSensorTest(unittest.TestCase):
    def test_raw_sensor_spike_ignored_sustained_change_applied(self):
        result = run(
            [
                {"name": "baseline", "steps": [*setup_steps(), lux(450, RAW), {"wait": 65}]},
                {"name": "spike", "steps": [lux(650, RAW), {"wait": 5}, lux(450, RAW), {"wait": 5}]},
                {"name": "sustained", "steps": [lux(950, RAW), {"wait": 70}]},
            ]
        )
        segments = result["segments"]
        self.assertEqual(last_pct(segments["baseline"], AMBIENT), 40)
        self.assertEqual(last_pct(segments["baseline"], CAMERA), 20)
        self.assertEqual(segments["spike"], [])
        # The target at 950 lx is 15 %; the 3-point deadband may stop the ramp up to 2 points short.
        self.assertLess(abs(last_pct(segments["sustained"], AMBIENT) - 15), 3, segments["sustained"])


class SpillCompensationTest(unittest.TestCase):
    """The desk sensor sees the Elgatos' own light. With spill 0.5 lx per brightness point
    (summed over both lights), each report is corrected by the lights' level at that moment,
    so the automation reacts to daylight only and does not chase its own output."""

    def test_spill_subtracted_at_report_time_only(self):
        tuning = {"dark_lux": 10, "bright_lux": 60, "min_pct": 5, "max_pct": 50, "camera_ratio": 100, "spill_lux_per_pct": 0.5}
        result = run(
            [
                {
                    "name": "first_report",
                    # Both lights at 50 % add 50 lx: 70 lx raw is 20 lx of daylight -> 41 %.
                    "steps": [
                        light(AMBIENT, "on", 128),
                        light(CAMERA, "on", 128),
                        *(number(k, v) for k, v in tuning.items()),
                        switch(True),
                        lux(70, RAW),
                        {"wait": 65},
                    ],
                },
                # The lights moved to 41 %; until the sensor reports again the daylight estimate holds.
                {"name": "between_reports", "steps": [{"wait": 30}]},
                # Next report at the new light level: 20 lx daylight + 41 lx spill = 61 lx -> no change.
                {"name": "next_report", "steps": [lux(61, RAW), {"wait": 65}]},
            ]
        )
        segments = result["segments"]
        self.assertEqual(last_pct(segments["first_report"], AMBIENT), 41)
        self.assertEqual(last_pct(segments["first_report"], CAMERA), 41)
        self.assertEqual(segments["between_reports"], [])
        self.assertEqual(segments["next_report"], [])
        self.assertEqual(float(result["states"][SMOOTHED]["state"]), 20)


class RestartTest(unittest.TestCase):
    def test_tuning_survives_restart(self):
        directory = Path(tempfile.mkdtemp(prefix="ha-probe-restart-"))
        self.addCleanup(shutil.rmtree, directory, True)
        run([{"name": "tune", "steps": [*setup_steps(), number("spill_lux_per_pct", 0.5)]}], config_dir=directory)
        states = run([], config_dir=directory)["states"]
        for name, value in {**TUNING, "spill_lux_per_pct": 0.5}.items():
            self.assertEqual(float(states[f"input_number.desk_face_light_{name}"]["state"]), value, name)
        self.assertEqual(states[SWITCH]["state"], "on")


if __name__ == "__main__":
    unittest.main()
