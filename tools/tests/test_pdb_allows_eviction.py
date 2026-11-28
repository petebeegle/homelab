"""No PodDisruptionBudget in kubernetes/apps may forbid every voluntary eviction of its workload.

A PDB with `minAvailable` >= the replicas it covers (or `maxUnavailable: 0`) never allows an
eviction, so a node drain waits on it until the drain times out. Talos waits its full drain
timeout on every node shutdown, which stalled the development apply on 2026-11-28 on homepage.

This renders every app path a cluster's Flux Kustomization points at with `kubectl kustomize`
(without Flux variable substitution) and checks the PDBs it finds against the Deployments and
StatefulSets they select. PDBs a HelmRelease renders at deploy time are not visible here.
"""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
CLUSTERS = REPO_ROOT / "kubernetes" / "clusters"
APP_PATH = re.compile(r"(?m)^\s*path:\s*\./(kubernetes/apps/\S+?)/?\s*$")
WORKLOAD_KINDS = {"Deployment", "StatefulSet"}

# PDBs allowed to block every eviction, keyed by (rendered path, namespace, name), with the reason.
# Keep it empty: a PDB here stalls every drain and upgrade of the node its pod runs on.
ALLOWED_BLOCKING: dict[tuple[str, str, str], str] = {}


def documents(text: str) -> list[list[str]]:
    return [doc.splitlines() for doc in re.split(r"(?m)^---\s*$", text) if doc.strip()]


def scalar(lines: list[str], key: str, indent: int) -> str | None:
    """The value of `key` at exactly `indent` spaces (kubectl kustomize output is normalized)."""
    prefix = " " * indent + key + ":"
    for line in lines:
        if line.startswith(prefix + " "):
            return line[len(prefix) :].strip().strip("'\"")
    return None


def mapping(lines: list[str], path: list[str]) -> dict[str, str] | None:
    """The flat string map at a nested key path, or None if the path is absent."""
    start = 0
    for depth, key in enumerate(path):
        header = " " * (2 * depth) + key + ":"
        for index in range(start, len(lines)):
            if lines[index] == header:
                start = index + 1
                break
            line = lines[index]
            if line.strip() and len(line) - len(line.lstrip()) < 2 * depth:
                return None
        else:
            return None
    result: dict[str, str] = {}
    indent = 2 * len(path)
    for line in lines[start:]:
        if not line.strip():
            continue
        if len(line) - len(line.lstrip()) < indent:
            break
        key, _, value = line.strip().partition(":")
        result[key] = value.strip().strip("'\"")
    return result


def namespace_of(lines: list[str]) -> str:
    return scalar(lines, "namespace", 2) or "default"


def name_of(lines: list[str]) -> str:
    return scalar(lines, "name", 2) or "?"


def disruption_allowed(min_available: str | None, max_unavailable: str | None, pods: int) -> bool:
    """Whether the budget allows at least one eviction when all `pods` are healthy."""
    if max_unavailable is not None:
        if max_unavailable.endswith("%"):
            return math.ceil(int(max_unavailable[:-1]) * pods / 100) >= 1
        return int(max_unavailable) >= 1
    if min_available is None:
        return True
    if min_available.endswith("%"):
        required = math.ceil(int(min_available[:-1]) * pods / 100)
    else:
        required = int(min_available)
    return pods - required >= 1


def blocking_budgets(rendered: str) -> list[str]:
    """Each PDB in a rendered manifest set that forbids evicting any pod it covers."""
    docs = documents(rendered)
    workloads = []
    for lines in docs:
        if scalar(lines, "kind", 0) in WORKLOAD_KINDS:
            replicas = scalar(lines, "replicas", 2)
            labels = mapping(lines, ["spec", "template", "metadata", "labels"]) or {}
            workloads.append((namespace_of(lines), name_of(lines), int(replicas or 1), labels))
    blocking = []
    for lines in docs:
        if scalar(lines, "kind", 0) != "PodDisruptionBudget":
            continue
        namespace = namespace_of(lines)
        if mapping(lines, ["spec", "selector", "matchExpressions"]) is not None:
            raise AssertionError(f"PDB {namespace}/{name_of(lines)} uses matchExpressions; extend this test")
        selector = mapping(lines, ["spec", "selector", "matchLabels"]) or {}
        matched = [
            (name, replicas)
            for ns, name, replicas, labels in workloads
            if ns == namespace and selector.items() <= labels.items()
        ]
        pods = sum(replicas for _, replicas in matched)
        if pods == 0:
            continue
        min_available = scalar(lines, "minAvailable", 2)
        max_unavailable = scalar(lines, "maxUnavailable", 2)
        if not disruption_allowed(min_available, max_unavailable, pods):
            budget = f"minAvailable: {min_available}" if max_unavailable is None else f"maxUnavailable: {max_unavailable}"
            workloads_text = ", ".join(f"{name} ({replicas} replicas)" for name, replicas in matched)
            blocking.append(f"{namespace}/{name_of(lines)} ({budget}) covers {workloads_text}")
    return blocking


def app_paths() -> list[str]:
    paths = set()
    for manifest in CLUSTERS.rglob("*.yaml"):
        paths.update(APP_PATH.findall(manifest.read_text(encoding="utf-8")))
    return sorted(paths)


def kustomize(relative: str) -> str:
    if shutil.which("kubectl") is None:
        if os.environ.get("GITHUB_ACTIONS"):
            raise AssertionError("kubectl is required in CI to render the app manifests")
        raise unittest.SkipTest("kubectl not installed")
    result = subprocess.run(["kubectl", "kustomize", relative], cwd=REPO_ROOT, capture_output=True, text=True)
    assert result.returncode == 0, f"kubectl kustomize {relative} failed: {result.stderr}"
    return result.stdout


DEPLOYMENT = """\
apiVersion: apps/v1
kind: Deployment
metadata:
  name: app
  namespace: ns
spec:
  replicas: {replicas}
  selector:
    matchLabels:
      app: app
  template:
    metadata:
      annotations:
        note: x
      labels:
        app: app
    spec:
      containers:
      - name: app
"""

PDB = """\
apiVersion: policy/v1
kind: PodDisruptionBudget
metadata:
  name: app
  namespace: {namespace}
spec:
  {budget}
  selector:
    matchLabels:
      app: app
"""


def rendered(replicas: int, budget: str, namespace: str = "ns") -> str:
    return DEPLOYMENT.format(replicas=replicas) + "---\n" + PDB.format(budget=budget, namespace=namespace)


class DisruptionRuleTest(unittest.TestCase):
    def test_min_available_equal_to_replicas_blocks(self) -> None:
        self.assertEqual(len(blocking_budgets(rendered(1, "minAvailable: 1"))), 1)
        self.assertEqual(len(blocking_budgets(rendered(2, "minAvailable: 2"))), 1)

    def test_min_available_below_replicas_allows(self) -> None:
        self.assertEqual(blocking_budgets(rendered(2, "minAvailable: 1")), [])

    def test_percentages_round_like_kubernetes(self) -> None:
        self.assertEqual(len(blocking_budgets(rendered(1, "minAvailable: 50%"))), 1)
        self.assertEqual(blocking_budgets(rendered(3, "minAvailable: 50%")), [])
        self.assertEqual(blocking_budgets(rendered(1, "maxUnavailable: 10%")), [])
        self.assertEqual(len(blocking_budgets(rendered(3, "maxUnavailable: 0%"))), 1)

    def test_max_unavailable(self) -> None:
        self.assertEqual(blocking_budgets(rendered(1, "maxUnavailable: 1")), [])
        self.assertEqual(len(blocking_budgets(rendered(3, "maxUnavailable: 0"))), 1)

    def test_pdb_in_other_namespace_or_scaled_to_zero_is_ignored(self) -> None:
        self.assertEqual(blocking_budgets(rendered(1, "minAvailable: 1", namespace="other")), [])
        self.assertEqual(blocking_budgets(rendered(0, "minAvailable: 1")), [])


class AppBudgetsAllowEvictionTest(unittest.TestCase):
    def test_app_paths_are_found(self) -> None:
        self.assertIn("kubernetes/apps/homepage", app_paths())

    def test_no_app_pdb_blocks_every_eviction(self) -> None:
        failures = []
        for path in app_paths():
            for budget in blocking_budgets(kustomize(path)):
                namespace, name = budget.split(" ", 1)[0].split("/", 1)
                if (path, namespace, name) not in ALLOWED_BLOCKING:
                    failures.append(f"{path}: {budget}")
        self.assertEqual(
            failures,
            [],
            "these PodDisruptionBudgets allow no voluntary eviction, so a node drain waits on them "
            "until it times out; lower minAvailable below the replicas, use maxUnavailable, or remove the PDB",
        )


if __name__ == "__main__":
    unittest.main()
