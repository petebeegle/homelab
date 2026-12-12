"""Guardrails on the dev box: Tetragon watches it in log-only mode, and Grafana shows and alerts
on what it sees (docs/runbooks/devbox.md#guardrails-and-alerts)."""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]
TETRAGON = REPO_ROOT / "kubernetes" / "infra" / "controllers" / "tetragon"
PROD = REPO_ROOT / "kubernetes" / "clusters" / "production"
APP = REPO_ROOT / "kubernetes" / "apps" / "devbox"
POLICY = APP / "tracing-policy.yaml"
GRAFANA = REPO_ROOT / "kubernetes" / "infra" / "monitoring" / "grafana"
RULES = GRAFANA / "alerting" / "alert-rules-devbox.yaml"
DASHBOARDS = GRAFANA / "dashboards"


def read(path: Path) -> str:
    assert path.exists(), f"missing: {path.relative_to(REPO_ROOT)}"
    return path.read_text(encoding="utf-8")


def rule(text: str, uid: str) -> str:
    match = re.search(rf"(?ms)^    - uid: {re.escape(uid)}\n(.*?)(?=^    - uid: |\Z)", text)
    assert match, f"no alert rule {uid}"
    return match.group(1)


class TetragonInstallTest(unittest.TestCase):
    def setUp(self) -> None:
        self.app = read(TETRAGON / "app.yaml")

    def test_production_installs_it_after_cilium(self) -> None:
        self.assertRegex(read(PROD / "infra" / "kustomization.yaml"), r"(?m)^  - tetragon\.yaml$")
        flux = read(PROD / "infra" / "tetragon.yaml")
        self.assertRegex(flux, r"(?m)^  name: tetragon$")
        self.assertRegex(flux, r"(?m)^  path: \./kubernetes/infra/controllers/tetragon$")
        self.assertRegex(flux, r"(?m)^    - name: cilium$")

    def test_chart_is_pinned_from_the_cilium_repository(self) -> None:
        self.assertRegex(self.app, r"(?m)^      chart: tetragon$")
        self.assertRegex(self.app, r'(?m)^      version: "\d+\.\d+\.\d+"$')
        self.assertRegex(self.app, r"(?m)^        name: cilium$")

    def test_exports_only_the_dev_box_events(self) -> None:
        # The chart's default exports every exec on every node into Loki.
        allow = re.search(r"(?m)^      exportAllowList: '(.+)'$", self.app)
        self.assertIsNotNone(allow)
        self.assertEqual(json.loads(allow.group(1)), {"namespace": ["devbox"], "event_set": ["PROCESS_EXEC", "PROCESS_KPROBE"]})

    def test_alloy_scrapes_its_metrics(self) -> None:
        self.assertRegex(self.app, r'(?m)^      prometheus\.io/scrape: "true"$')
        self.assertRegex(self.app, r'(?m)^      prometheus\.io/port: "2112"$')


class TracingPolicyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.policy = read(POLICY)

    def test_is_namespaced_to_the_dev_box_and_applied_with_it(self) -> None:
        self.assertRegex(read(APP / "kustomization.yaml"), r"(?m)^  - tracing-policy\.yaml$")
        self.assertRegex(self.policy, r"(?m)^kind: TracingPolicyNamespaced$")
        self.assertRegex(self.policy, r"(?m)^  name: devbox-guardrails$")
        self.assertRegex(self.policy, r"(?m)^  namespace: devbox$")
        self.assertRegex(read(PROD / "apps" / "devbox.yaml"), r"(?m)^    - name: tetragon$")

    def test_only_logs(self) -> None:
        for action in ("Sigkill", "Signal", "Override", "NotifyEnforcer"):
            self.assertNotIn(action, self.policy)

    def test_watches_credentials_escapes_and_privilege_changes(self) -> None:
        for hook in ("security_file_permission", "security_bprm_check", "sys_setuid", "sys_setgid", "sys_ptrace"):
            self.assertRegex(self.policy, rf'(?m)^    - call: "?{hook}"?$')
        for path in ("/home/vscode/.kube/config", "/home/vscode/.talos/", "/var/run/secrets/kubernetes.io/"):
            self.assertRegex(self.policy, rf'(?m)^\s+- "?{re.escape(path)}"?$')
        for binary in ("/nsenter", "/unshare", "/mount", "/sudo", "/insmod"):
            self.assertRegex(self.policy, rf'(?m)^\s+- "?{re.escape(binary)}"?$')
        # The development kubeconfig is the box's job; reading it is not an event.
        self.assertNotRegex(self.policy, r'(?m)^\s+- "?/var/run/dev-cluster')


class DevboxAlertsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.rules = read(RULES)

    def test_rule_group_is_provisioned(self) -> None:
        self.assertRegex(read(GRAFANA / "alerting" / "kustomization.yaml"), r"(?m)^  - alert-rules-devbox\.yaml$")
        self.assertRegex(self.rules, r"(?m)^kind: GrafanaAlertRuleGroup$")

    def test_alerts_on_any_guardrail_event(self) -> None:
        body = rule(self.rules, "devbox-guardrail-event")
        self.assertIn('tetragon_policy_events_total{policy="devbox-guardrails"}', body)
        self.assertRegex(body, r"(?m)^      noDataState: OK$", "no events yet is not an alert")

    def test_alerts_when_the_box_is_down_or_restarting(self) -> None:
        down = rule(self.rules, "devbox-unavailable")
        self.assertIn('exported_namespace="devbox",deployment="devbox"', down)
        self.assertRegex(down, r"(?m)^      noDataState: OK$", "a suspended or absent box is not an alert")
        restarts = rule(self.rules, "devbox-restarting")
        self.assertIn("kube_pod_container_status_restarts_total", restarts)

    def test_alerts_are_warnings_routed_like_the_rest(self) -> None:
        for uid in ("devbox-guardrail-event", "devbox-unavailable", "devbox-restarting"):
            body = rule(self.rules, uid)
            self.assertRegex(body, r"(?m)^        severity: warning$")
            self.assertRegex(body, r"(?m)^        component: devbox$")
            self.assertIn("docs/runbooks/devbox.md", body)


class DevboxDashboardTest(unittest.TestCase):
    def test_dashboard_is_provisioned_and_shows_events_and_health(self) -> None:
        kustomization = read(DASHBOARDS / "kustomization.yaml")
        self.assertIn("dashboard.json=devbox-dashboard.json", kustomization)
        self.assertRegex(kustomization, r"(?m)^  - devbox-dashboard\.yaml$")
        dashboard = json.loads(read(DASHBOARDS / "devbox-dashboard.json"))
        self.assertEqual(dashboard["uid"], "devbox")
        targets = [t.get("expr", "") for p in dashboard["panels"] for t in p.get("targets", [])]
        self.assertTrue(any("tetragon_policy_events_total" in e for e in targets))
        self.assertTrue(any("process_kprobe" in e for e in targets))
        self.assertTrue(any("process_exec" in e for e in targets))
        self.assertTrue(any("kube_pod_container_status_restarts_total" in e for e in targets))


if __name__ == "__main__":
    unittest.main()
