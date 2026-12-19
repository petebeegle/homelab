"""CI installs an exact Helm, and Renovate moves it through one PR.

azure/setup-helm without `version` installs the newest Helm on every run. Helm
v4.3.3 (2026-12-06) began refusing the immich chart's external schema $ref and
the republished grafana-operator 5.25.0, and turned Flux render red on main
with no change in this repo.

Renovate's github-actions manager reads setup-helm's `with: version` itself
(depType uses-with). A `# renovate:` comment on the same line made the regex
manager open a second PR for every Helm release (#645 and #646).
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = sorted((ROOT / ".github").rglob("*.y*ml"))
STEP = re.compile(r"(?m)^( *)- (?:name: [^\n]*\n *)?uses: azure/setup-helm@[^\n]*\n(?P<rest>(?:\1  [^\n]*\n)*)")
PIN = re.compile(r'(?m)^\s*version: "(v\d+\.\d+\.\d+)"$')


def setup_helm_steps() -> list[tuple[str, str]]:
    steps = []
    for path in WORKFLOWS:
        for match in STEP.finditer(path.read_text(encoding="utf-8")):
            steps.append((path.relative_to(ROOT).as_posix(), match.group("rest")))
    return steps


class CiHelmPinTest(unittest.TestCase):
    def test_every_setup_helm_step_pins_an_exact_version(self) -> None:
        steps = setup_helm_steps()
        self.assertTrue(steps, "no azure/setup-helm step found")
        for name, body in steps:
            with self.subTest(workflow=name):
                self.assertRegex(body, PIN)

    def test_all_steps_pin_the_same_helm(self) -> None:
        versions = {match for _, body in setup_helm_steps() for match in PIN.findall(body)}
        self.assertEqual(len(versions), 1, versions)

    def test_only_the_github_actions_manager_tracks_the_pin(self) -> None:
        for name, body in setup_helm_steps():
            with self.subTest(workflow=name):
                self.assertNotIn("# renovate:", body)


if __name__ == "__main__":
    unittest.main()
