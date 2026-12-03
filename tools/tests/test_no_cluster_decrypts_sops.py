"""No cluster decrypts SOPS.

Secrets reach both clusters from 1Password through OnePasswordItems. Nothing a
cluster applies may need SOPS decryption, no Flux Kustomization may ask for it,
and no bootstrap may install an age key: a cluster holding that key could read
every secret in the repo's history.
"""

from __future__ import annotations

import re
import subprocess
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CLUSTERS = ("development", "production")
BOOTSTRAP_SCRIPT = REPO_ROOT / "terraform/scripts/install-flux-bootstrap-secrets.sh"


def documents(text: str) -> list[str]:
    return [d for d in re.split(r"(?m)^---\s*$", text) if d.strip()]


def cluster_files(cluster: str) -> list[Path]:
    return [f for f in sorted((REPO_ROOT / "kubernetes/clusters" / cluster).rglob("*.yaml")) if f.name != "gotk-components.yaml"]


def flux_kustomization_paths(cluster: str) -> dict[str, str]:
    """name -> spec.path of every Flux Kustomization the cluster builds from this repo."""
    paths: dict[str, str] = {}
    for file in cluster_files(cluster):
        for doc in documents(file.read_text(encoding="utf-8")):
            if not (re.search(r"(?m)^apiVersion: kustomize\.toolkit\.fluxcd\.io/", doc) and re.search(r"(?m)^kind: Kustomization$", doc)):
                continue
            if not re.search(r"(?m)^    name: flux-system$", doc):
                continue  # built from another source; its path is not in this repo
            name = re.search(r"(?m)^  name: (\S+)", doc).group(1)
            paths[name] = re.search(r"(?m)^  path: (\S+)", doc).group(1)
    return paths


class NoClusterDecryptsSopsTest(unittest.TestCase):
    def test_no_flux_kustomization_decrypts(self) -> None:
        offenders = [
            str(file.relative_to(REPO_ROOT))
            for cluster in CLUSTERS
            for file in cluster_files(cluster)
            if re.search(r"(?m)^\s*decryption:|sops-age", file.read_text(encoding="utf-8"))
        ]
        self.assertEqual(offenders, [], "no cluster may decrypt SOPS")

    def test_nothing_a_cluster_applies_is_sops_encrypted(self) -> None:
        for cluster in CLUSTERS:
            paths = flux_kustomization_paths(cluster)
            self.assertIn("cert-manager", paths, cluster)
            encrypted: list[str] = []
            for name, path in sorted(paths.items()):
                result = subprocess.run(["kubectl", "kustomize", path], cwd=REPO_ROOT, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, f"kubectl kustomize {path} ({cluster}/{name}) failed: {result.stderr}")
                for doc in documents(result.stdout):
                    if re.search(r"(?m)^sops:", doc):
                        kind = re.search(r"(?m)^kind: (\S+)", doc).group(1)
                        object_name = re.search(r"(?m)^  name: (\S+)", doc).group(1)
                        encrypted.append(f"{cluster}/{name}: {kind}/{object_name}")
            self.assertEqual(encrypted, [], f"{cluster} would apply SOPS-encrypted objects")

    def test_no_bootstrap_installs_an_age_key(self) -> None:
        self.assertNotRegex(BOOTSTRAP_SCRIPT.read_text(encoding="utf-8"), r"(?i)sops|age_key|agekey")
        for root in CLUSTERS:
            main = (REPO_ROOT / "terraform" / root / "main.tf").read_text(encoding="utf-8")
            self.assertNotIn("FLUX_BOOTSTRAP_SECRET_PROVIDER", main, f"terraform/{root}: the bootstrap has one mode")


if __name__ == "__main__":
    unittest.main()
