"""chart_versions: the chart versions a PR newly pins in development, and whether they are published."""
from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from test_affected_dev import kustomization, make_tree, need_kubectl, write

import chart_versions
from chart_versions import Chart

OCI = "oci://ghcr.io/example/charts"
HTTP = "https://charts.example.com"

SOURCE = """\
---
apiVersion: source.toolkit.fluxcd.io/v1
kind: HelmRepository
metadata:
  name: {name}
  namespace: flux-system
spec:
  interval: 12h
  url: {url}
"""

RELEASE = """\
---
apiVersion: helm.toolkit.fluxcd.io/v2
kind: HelmRelease
metadata:
  name: {name}
  namespace: apps
spec:
  interval: 30m
  chart:
    spec:
      chart: {name}
      version: {version}
      sourceRef:
        kind: HelmRepository
        name: {source}
        namespace: flux-system
  values:
    chart: decoy
"""


def helm(returncode: int, stderr: str = ""):
    """A fake `subprocess.run` that answers every command alike and records it."""
    calls: list[list[str]] = []

    def run(args, **_kwargs):
        calls.append(list(args))
        return subprocess.CompletedProcess(args, returncode, stdout="", stderr=stderr)

    run.calls = calls
    return run


class NewChartsTest(unittest.TestCase):
    def setUp(self) -> None:
        need_kubectl()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base, self.head = Path(tmp.name) / "base", Path(tmp.name) / "head"
        for root in (self.base, self.head):
            make_tree(root)
            # The repository is in another Kustomization than the release that uses it.
            write(root, "kubernetes/infra/cilium/cm.yaml", SOURCE.format(name="repo", url=OCI))
            self.release(root, "1.0.0")

    def release(self, root: Path, version: str, source: str = "repo") -> None:
        write(root, "kubernetes/apps/app/base/cm.yaml", RELEASE.format(name="app", version=version, source=source))

    def test_an_unchanged_version_is_not_new(self) -> None:
        self.assertEqual(chart_versions.new_charts(self.base, self.head), [])

    def test_a_changed_version_is_new_with_its_repository(self) -> None:
        self.release(self.head, "2.0.0")
        self.assertEqual(chart_versions.new_charts(self.base, self.head), [Chart("app", "2.0.0", OCI)])

    def test_a_version_overridden_by_the_development_overlay_is_found(self) -> None:
        patch = (
            "patches:\n  - target:\n      kind: HelmRelease\n    patch: |-\n"
            "      - op: replace\n        path: /spec/chart/spec/version\n        value: 3.0.0\n"
        )
        write(self.head, "kubernetes/apps/app/development/kustomization.yaml", kustomization("../base") + patch)
        self.assertEqual(chart_versions.new_charts(self.base, self.head), [Chart("app", "3.0.0", OCI)])

    def test_a_production_only_version_is_ignored(self) -> None:
        write(self.head, "kubernetes/infra/prod-only/cm.yaml", RELEASE.format(name="prod", version="9", source="repo"))
        self.assertEqual(chart_versions.new_charts(self.base, self.head), [])

    def test_a_new_repository_url_makes_the_chart_new(self) -> None:
        write(self.head, "kubernetes/infra/cilium/cm.yaml", SOURCE.format(name="repo", url=HTTP))
        self.assertEqual(chart_versions.new_charts(self.base, self.head), [Chart("app", "1.0.0", HTTP)])

    def test_a_quoted_version_is_unquoted(self) -> None:
        self.release(self.head, '"2.0"')
        self.assertEqual(chart_versions.new_charts(self.base, self.head), [Chart("app", "2.0", OCI)])

    def test_what_cannot_be_looked_up_is_left_to_the_deploy(self) -> None:
        for version, source in (("${chart_version}", "repo"), ("2.0.0", "unknown-repo")):
            with self.subTest(version=version, source=source):
                self.release(self.head, version, source)
                self.assertEqual(chart_versions.new_charts(self.base, self.head), [])


class MissingTest(unittest.TestCase):
    def test_a_published_chart_is_not_missing(self) -> None:
        self.assertIsNone(chart_versions.missing([Chart("app", "1.0.0", OCI)], run=helm(0)))

    def test_an_oci_chart_that_is_not_found_is_named(self) -> None:
        run = helm(1, 'Error: failed to perform "FetchReference" on source: ghcr.io/example/charts/app:9.9.9: not found')
        reason = chart_versions.missing([Chart("app", "9.9.9", OCI)], run=run)
        self.assertEqual(reason, f"chart app 9.9.9 is not published in {OCI}")
        self.assertEqual(run.calls, [["helm", "show", "chart", f"{OCI}/app", "--version=9.9.9"]])

    def test_an_http_chart_that_is_not_found_is_named(self) -> None:
        run = helm(1, f'Error: chart "app" version "9.9.9" not found in {HTTP} repository')
        reason = chart_versions.missing([Chart("app", "9.9.9", HTTP)], run=run)
        self.assertEqual(reason, f"chart app 9.9.9 is not published in {HTTP}")
        self.assertEqual(run.calls, [["helm", "show", "chart", "app", f"--repo={HTTP}", "--version=9.9.9"]])

    def test_every_missing_chart_is_named(self) -> None:
        charts = [Chart("a", "1", OCI), Chart("b", "2", OCI)]
        reason = chart_versions.missing(charts, run=helm(1, "Error: x: not found"))
        self.assertEqual(reason, f"chart a 1 is not published in {OCI}; chart b 2 is not published in {OCI}")

    def test_a_registry_that_cannot_answer_does_not_count_as_missing(self) -> None:
        for error in ("Error: dial tcp: lookup charts.example.com: no such host", "Error: 503 Service Unavailable"):
            with self.subTest(error=error):
                self.assertIsNone(chart_versions.missing([Chart("app", "1.0.0", HTTP)], run=helm(1, error)))

    def test_a_lookup_that_hangs_does_not_count_as_missing(self) -> None:
        def run(args, **kwargs):
            raise subprocess.TimeoutExpired(args, kwargs["timeout"])

        self.assertIsNone(chart_versions.missing([Chart("app", "1.0.0", OCI)], run=run))


if __name__ == "__main__":
    unittest.main()
