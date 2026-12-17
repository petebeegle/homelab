"""CI installs an exact Helm, and Renovate moves it through a PR.

azure/setup-helm without `version` installs the newest Helm on every run. Helm
v4.3.3 (2026-12-06) began refusing the immich chart's external schema $ref and
the republished grafana-operator 5.25.0, and turned Flux render red on main
with no change in this repo.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = sorted((ROOT / ".github").rglob("*.y*ml"))
STEP = re.compile(r"(?m)^( *)- (?:name: [^\n]*\n *)?uses: azure/setup-helm@[^\n]*\n(?P<rest>(?:\1  [^\n]*\n)*)")
PIN = re.compile(
    r'# renovate: datasource=github-releases depName=helm/helm\n\s*version: "v\d+\.\d+\.\d+"'
)


class CiHelmPinTest(unittest.TestCase):
    def test_every_setup_helm_step_pins_a_version_renovate_tracks(self) -> None:
        steps = []
        for path in WORKFLOWS:
            text = path.read_text(encoding="utf-8")
            for match in STEP.finditer(text):
                steps.append((path.relative_to(ROOT).as_posix(), match.group("rest")))
        self.assertTrue(steps, "no azure/setup-helm step found")
        for name, body in steps:
            with self.subTest(workflow=name):
                self.assertRegex(body, PIN)

    def test_all_steps_pin_the_same_helm(self) -> None:
        versions = {
            version
            for path in WORKFLOWS
            for version in re.findall(r'depName=helm/helm\n\s*version: "(v[^"]+)"', path.read_text(encoding="utf-8"))
        }
        self.assertEqual(len(versions), 1, versions)


if __name__ == "__main__":
    unittest.main()
