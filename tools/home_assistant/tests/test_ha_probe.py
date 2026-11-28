"""Self-test for the Docker Home Assistant probe (tools/home_assistant/ha_probe.py)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ha_probe  # noqa: E402

PACKAGE = """
automation:
  - id: probe_self_test
    alias: Probe self test
    triggers:
      - trigger: state
        entity_id: sensor.probe_x
    actions:
      - action: light.turn_on
        target:
          entity_id: light.probe
        data:
          brightness_pct: "{{ trigger.to_state.state | int }}"
"""


class PinnedImageTest(unittest.TestCase):
    def test_pinned_image_matches_deployment(self):
        image = ha_probe.pinned_image()
        self.assertTrue(image.startswith("ghcr.io/home-assistant/home-assistant:"), image)
        deployment = (ha_probe.REPO_ROOT / "kubernetes/apps/home-assistant/base/deployment.yaml").read_text()
        self.assertIn(f"image: {image}\n", deployment)


class ProbeTest(unittest.TestCase):
    def test_captures_automation_light_call(self):
        result = ha_probe.run_probe(
            {"self_test.yaml": PACKAGE},
            [
                {
                    "name": "fire",
                    "steps": [
                        {"set": "light.probe", "state": "on"},
                        {"set": "sensor.probe_x", "state": "42"},
                    ],
                }
            ],
        )
        self.assertEqual(
            result["segments"]["fire"],
            [{"domain": "light", "service": "turn_on", "data": {"entity_id": ["light.probe"], "brightness_pct": 42}}],
        )
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["states"]["light.probe"]["attributes"]["brightness"], 107)

    def test_reports_invalid_package_as_error(self):
        result = ha_probe.run_probe({"broken.yaml": "input_number:\n  broken:\n    min: 0\n"}, [])
        self.assertTrue(any("input_number" in line for line in result["errors"]), result["errors"])


if __name__ == "__main__":
    unittest.main()
