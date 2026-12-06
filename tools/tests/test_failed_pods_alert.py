"""The generic Failed Pods alert must skip CronJobs that have their own, debounced alert.

A failed run of such a CronJob keeps its pod until the Job's TTL expires, so the
generic rule would fire for most of that time on a single transient failure that
the dedicated alert deliberately tolerates.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RULES = REPO_ROOT / "kubernetes/infra/monitoring/grafana/alerting/alert-rules-kubernetes.yaml"

# namespace -> pod-name prefix of a CronJob whose failures another alert already covers.
COVERED_ELSEWHERE = {
    "synthetics": "synthetic-smoke",  # Synthetic Smoke Repeated Failures
    "ci-runner": "dev-probe",  # Development Cluster Unhealthy
}


def failed_pods_expr() -> str:
    text = RULES.read_text(encoding="utf-8")
    rule = text.split("uid: kubernetes-failed-pods", 1)[1].split("\n    - uid:", 1)[0]
    match = re.search(r"expr: (.+)", rule)
    assert match, "kubernetes-failed-pods has no expr"
    return match.group(1)


class FailedPodsAlertTest(unittest.TestCase):
    def test_cronjobs_with_their_own_alert_are_excluded(self) -> None:
        expr = failed_pods_expr()
        for namespace, prefix in COVERED_ELSEWHERE.items():
            for label in ("namespace", "exported_namespace"):
                with self.subTest(namespace=namespace, label=label):
                    self.assertIn(
                        f'unless kube_pod_status_phase{{phase="Failed",{label}="{namespace}",pod=~"{prefix}-.+"}}',
                        expr,
                    )


if __name__ == "__main__":
    unittest.main()
