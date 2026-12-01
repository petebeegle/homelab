"""Production workloads moved from SOPS to 1Password read only the 1Password Secret.

Issue #490 moves production Secrets in batches. For each migrated Secret, the
workload reads the operator-generated `<legacy>-onepassword` Secret and the SOPS
file is gone. A production Flux Kustomization keeps `decryption:` only while its
path still renders a SOPS-encrypted object. Add an entry to MIGRATED as each
batch lands.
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

# (directory under kubernetes/, namespace, legacy Secret name)
MIGRATED: list[tuple[str, str, str]] = [
    ("apps/access-broker", "access-broker", "access-broker-secret"),
    ("apps/cloudflare-tunnels", "cloudflare", "tunnel-credentials"),
    ("apps/foundryvtt", "foundryvtt", "foundryvtt-secret"),
    ("apps/home-assistant", "home-assistant", "home-assistant-secrets"),
    ("apps/immich", "immich", "immich-postgres-user"),
    ("apps/immich", "immich", "immich-secrets"),
    ("apps/jellyfin", "jellyfin", "jellyfin-secrets"),
    ("apps/pihole", "pihole", "pihole-admin-password"),
    ("apps/renovate", "renovate", "renovate-secret"),
    ("apps/valheim", "valheim", "valheim-secret"),
    ("clusters/production/apps/private/source", "flux-system", "homelab-private-deploy-key"),
    ("infra/authentik", "authentik", "authentik-secrets"),
    ("infra/controllers/cert-manager-development", "cert-manager", "cloudflare-api-token"),
    ("infra/monitoring/grafana", "grafana", "grafana-credentials"),
    ("infra/monitoring/grafana", "grafana", "grafana-env"),
    ("infra/monitoring/pretty-discord-alerts", "monitoring", "grafana-env"),
    ("infra/network/certs", "cert-manager", "cloudflare-api-token"),
    ("infra/network/vpn", "wireguard", "wireguard-env"),
]
DIRS = sorted({directory for directory, _, _ in MIGRATED})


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


def production_flux_kustomizations() -> dict[str, tuple[str, str]]:
    """name -> (spec.path, document) for every production Flux Kustomization built from this repo.

    Kustomizations whose sourceRef is another GitRepository have paths in that repo, not here.
    """
    found: dict[str, tuple[str, str]] = {}
    for file in sorted(PRODUCTION.rglob("*.yaml")):
        if file.name == "gotk-components.yaml":
            continue
        for doc in documents(file.read_text(encoding="utf-8")):
            if re.search(r"(?m)^apiVersion: kustomize\.toolkit\.fluxcd\.io/", doc) and re.search(
                r"(?m)^kind: Kustomization$", doc
            ):
                source = re.search(r"(?ms)^  sourceRef:\n(?:    .*\n)*?    name: (\S+)", doc)
                if source is None or source.group(1) != "flux-system":
                    continue
                name = re.search(r"(?m)^  name: (\S+)", doc).group(1)
                found[name] = (re.search(r"(?m)^  path: (\S+)", doc).group(1), doc)
    return found


def render(path: str) -> list[str]:
    result = subprocess.run(["kubectl", "kustomize", path], cwd=REPO_ROOT, capture_output=True, text=True)
    if result.returncode != 0:
        raise AssertionError(f"kubectl kustomize {path} failed: {result.stderr}")
    return documents(result.stdout)


def sops_objects(docs: list[str]) -> list[str]:
    return [re.search(r"(?m)^  name: (\S+)", d).group(1) for d in docs if re.search(r"(?m)^sops:", d)]


class LegacyReferenceTest(unittest.TestCase):
    def test_the_generated_name_is_not_a_legacy_reference(self) -> None:
        pattern = legacy_reference("renovate-secret")
        self.assertIsNone(pattern.search("name: renovate-secret-onepassword"))
        self.assertIsNotNone(pattern.search("name: renovate-secret\n"))
        self.assertIsNotNone(pattern.search("existingSecret: renovate-secret"))


class MigratedAppsTest(unittest.TestCase):
    def test_migrated_apps_read_only_the_onepassword_secret(self) -> None:
        for directory, namespace, legacy in MIGRATED:
            with self.subTest(directory=directory, secret=legacy):
                item = inventory_item(namespace, legacy)
                app_dir = REPO_ROOT / "kubernetes" / directory
                # The OnePasswordItem's provenance label names the legacy Secret on purpose.
                text = "\n".join(
                    line
                    for f in sorted(app_dir.rglob("*.yaml"))
                    for line in f.read_text(encoding="utf-8").splitlines()
                    if "homelab.petebeegle.com/legacy-secret:" not in line
                )
                self.assertIsNone(
                    legacy_reference(legacy).search(text),
                    f"{directory} still references the SOPS Secret {legacy}",
                )
                self.assertIn(item["generated_name"], text, f"{directory} must read {item['generated_name']}")

    def test_no_tool_generates_a_migrated_legacy_reference(self) -> None:
        # Tools that write manifests (the Foundry blue/green generator) must use the new name.
        # tools/onepassword keeps the legacy names on purpose: they are the inventory.
        sources = [
            f
            for f in sorted((REPO_ROOT / "tools").rglob("*.py"))
            if f.relative_to(REPO_ROOT / "tools").parts[0] != "onepassword"
            and "tests" not in f.relative_to(REPO_ROOT / "tools").parts
        ]
        for directory, _, legacy in MIGRATED:
            with self.subTest(directory=directory, secret=legacy):
                offenders = [
                    str(f.relative_to(REPO_ROOT))
                    for f in sources
                    if legacy_reference(legacy).search(f.read_text(encoding="utf-8"))
                ]
                self.assertEqual(offenders, [], f"{legacy} is still generated by a tool")

    def test_migrated_directories_render_no_sops_secret(self) -> None:
        for directory in DIRS:
            with self.subTest(directory=directory):
                self.assertEqual(sops_objects(render(f"kubernetes/{directory}")), [])

    def test_production_decrypts_only_where_sops_objects_remain(self) -> None:
        kustomizations = production_flux_kustomizations()
        self.assertIn("app-valheim", kustomizations)
        for name, (path, doc) in sorted(kustomizations.items()):
            if not re.search(r"(?m)^\s*decryption:", doc):
                continue
            with self.subTest(kustomization=name):
                self.assertNotEqual(
                    sops_objects(render(path)), [], f"{name} decrypts SOPS but {path} renders no SOPS object"
                )

    def test_the_onepassword_item_stays_in_production(self) -> None:
        items = PRODUCTION / "onepassword-items"
        kustomization = (items / "kustomization.yaml").read_text(encoding="utf-8")
        for directory, namespace, legacy in MIGRATED:
            with self.subTest(directory=directory, secret=legacy):
                generated = inventory_item(namespace, legacy)["generated_name"]
                file = f"{namespace}--{generated}.yaml"
                self.assertTrue((items / file).is_file(), f"{file} is missing")
                self.assertIn(f"  - {file}", kustomization)


if __name__ == "__main__":
    unittest.main()
