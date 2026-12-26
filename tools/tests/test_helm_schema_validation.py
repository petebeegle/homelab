"""Only HelmReleases whose chart Helm cannot validate may turn off values-schema validation.

Helm v4.3.3 and v3.22.2 (GHSA-93vf-7wpc-3qjq) refuse every `$ref` in a values.schema.json
that points outside the chart, with `external schema $ref resolution is not supported`. Such
a chart cannot be templated, installed or upgraded until its schema is inlined upstream, or
until the HelmRelease sets `disableSchemaValidation`. helm-controller reads the install and
upgrade settings separately; flux-local passes `--skip-schema-validation` if either is set,
so Flux render alone would not catch a release that sets only one of them.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KUBERNETES = ROOT / "kubernetes"

# File holding the HelmRelease -> why its chart cannot pass Helm's schema validation.
# Remove an entry once upstream ships a self-contained schema and the chart is bumped to it.
ALLOWED = {
    "kubernetes/apps/immich/base/app.yaml": (
        "immich chart 0.13.x $refs the bjw-s common schema on raw.githubusercontent.com; "
        "https://github.com/immich-app/immich-charts/issues/428"
    ),
}

SETTING = re.compile(r"(?m)^\s*disableSchemaValidation:\s*(\S+)\s*$")


def block(doc: str, key: str) -> str:
    """The lines nested under `  <key>:` directly below a HelmRelease's `spec:`."""
    match = re.search(rf"(?m)^  {key}:\n((?:    .*\n|\s*\n)*)", doc)
    return match.group(1) if match else ""


class HelmSchemaValidationTest(unittest.TestCase):
    def test_only_allowed_releases_disable_schema_validation(self) -> None:
        found = {
            path.relative_to(ROOT).as_posix()
            for path in KUBERNETES.rglob("*.y*ml")
            if any(value == "true" for value in SETTING.findall(path.read_text(encoding="utf-8")))
        }
        self.assertEqual(found, set(ALLOWED))

    def test_allowed_releases_disable_it_for_install_and_upgrade(self) -> None:
        for name in ALLOWED:
            text = (ROOT / name).read_text(encoding="utf-8")
            docs = [doc for doc in re.split(r"(?m)^---\s*$", text) if re.search(r"(?m)^kind: HelmRelease$", doc)]
            self.assertEqual(len(docs), 1, f"{name} should hold one HelmRelease")
            for key in ("install", "upgrade"):
                with self.subTest(file=name, action=key):
                    self.assertEqual(SETTING.findall(block(docs[0], key)), ["true"])


if __name__ == "__main__":
    unittest.main()
