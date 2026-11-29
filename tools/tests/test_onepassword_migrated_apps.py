"""Production apps moved from SOPS to 1Password read only the 1Password Secret.

Issue #490 moves production apps in batches. For each migrated Secret, the
app reads the operator-generated `<legacy>-onepassword` Secret and the SOPS
file is gone. An app with no SOPS files left has no `decryption:` in its
production Flux Kustomization. Add an entry to MIGRATED as each batch lands.
"""

from __future__ import annotations

import json
import re
import subprocess
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
INVENTORY = REPO_ROOT / "tools/onepassword/production_items.json"
PRODUCTION = REPO_ROOT / "kubernetes/clusters/production"

# app directory under kubernetes/apps -> (namespace, legacy Secret name)
MIGRATED: dict[str, tuple[str, str]] = {
    "pihole": ("pihole", "pihole-admin-password"),
    "renovate": ("renovate", "renovate-secret"),
    "valheim": ("valheim", "valheim-secret"),
}


def documents(text: str) -> list[str]:
    return [d for d in re.split(r"(?m)^---\s*$", text) if d.strip()]


def legacy_reference(legacy: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![-\w]){re.escape(legacy)}(?![-\w])")


def inventory_item(namespace: str, legacy: str) -> dict:
    items = json.loads(INVENTORY.read_text(encoding="utf-8"))["items"]
    matches = [i for i in items if i["namespace"] == namespace and i["legacy_name"] == legacy]
    if len(matches) != 1:
        raise AssertionError(f"{namespace}/{legacy} is not in {INVENTORY.name}")
    return matches[0]


def production_flux_kustomization(app_path: str) -> str:
    for file in sorted((PRODUCTION / "apps").glob("*.yaml")):
        for doc in documents(file.read_text(encoding="utf-8")):
            if re.search(rf"(?m)^  path: {re.escape(app_path)}$", doc):
                return doc
    raise AssertionError(f"no production Flux Kustomization has path {app_path}")


class LegacyReferenceTest(unittest.TestCase):
    def test_the_generated_name_is_not_a_legacy_reference(self) -> None:
        pattern = legacy_reference("renovate-secret")
        self.assertIsNone(pattern.search("name: renovate-secret-onepassword"))
        self.assertIsNotNone(pattern.search("name: renovate-secret\n"))
        self.assertIsNotNone(pattern.search("existingSecret: renovate-secret"))


class MigratedAppsTest(unittest.TestCase):
    def test_migrated_apps_read_only_the_onepassword_secret(self) -> None:
        for app, (namespace, legacy) in sorted(MIGRATED.items()):
            with self.subTest(app=app):
                item = inventory_item(namespace, legacy)
                app_dir = REPO_ROOT / "kubernetes/apps" / app
                text = "\n".join(
                    f.read_text(encoding="utf-8") for f in sorted(app_dir.rglob("*.yaml"))
                )
                self.assertIsNone(
                    legacy_reference(legacy).search(text),
                    f"{app} still references the SOPS Secret {legacy}",
                )
                self.assertIn(item["generated_name"], text, f"{app} must read {item['generated_name']}")

    def test_migrated_apps_render_no_sops_secret(self) -> None:
        for app in sorted(MIGRATED):
            with self.subTest(app=app):
                result = subprocess.run(
                    ["kubectl", "kustomize", f"kubernetes/apps/{app}"],
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                encrypted = [
                    re.search(r"(?m)^  name: (\S+)", d).group(1)
                    for d in documents(result.stdout)
                    if re.search(r"(?m)^sops:", d)
                ]
                self.assertEqual(encrypted, [], f"{app} still renders a SOPS-encrypted object")

    def test_migrated_apps_do_not_decrypt_in_production(self) -> None:
        for app in sorted(MIGRATED):
            with self.subTest(app=app):
                doc = production_flux_kustomization(f"./kubernetes/apps/{app}")
                self.assertNotRegex(doc, r"(?m)^\s*decryption:", f"app-{app} still decrypts SOPS")

    def test_the_onepassword_item_stays_in_production(self) -> None:
        items = PRODUCTION / "onepassword-items"
        kustomization = (items / "kustomization.yaml").read_text(encoding="utf-8")
        for app, (namespace, legacy) in sorted(MIGRATED.items()):
            with self.subTest(app=app):
                generated = inventory_item(namespace, legacy)["generated_name"]
                file = f"{namespace}--{generated}.yaml"
                self.assertTrue((items / file).is_file(), f"{file} is missing")
                self.assertIn(f"  - {file}", kustomization)


if __name__ == "__main__":
    unittest.main()
