"""Alert rules select kube-state-metrics series by the namespace they describe.

Alloy scrapes kube-state-metrics through its Service, so every kube_* series
carries `namespace="monitoring"` (where kube-state-metrics runs) and the
namespace of the object it describes as `exported_namespace`. A rule that
filters kube_* on `namespace="<app>"` matches nothing, and with `OR vector(0)`
it reads 0 for ever: Alloy DaemonSet Not Ready stayed silent through 12 days
of a not-Ready Alloy pod (2026-12-06 to 12-19).

A selector may name `namespace=` only next to the same selector with
`exported_namespace=`, as the Failed Pods rule does to cover both.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
ALERTING = REPO_ROOT / "kubernetes/infra/monitoring/grafana/alerting"
SELECTOR = re.compile(r"\b(kube_[a-z_]+)\{([^}]*)\}")
BARE_NAMESPACE = re.compile(r'(?<![\w])namespace=(?=")')


def expressions() -> list[tuple[str, str, str]]:
    found = []
    for path in sorted(ALERTING.glob("alert-rules-*.yaml")):
        uid = None
        for line in path.read_text(encoding="utf-8").splitlines():
            if match := re.search(r"uid: (\S+)", line):
                uid = match.group(1)
            if match := re.search(r"expr: (.*)", line):
                found.append((path.name, uid or "?", match.group(1)))
    return found


class KubeStateNamespaceTest(unittest.TestCase):
    def test_rules_are_found(self) -> None:
        self.assertGreater(len(expressions()), 20)

    def test_kube_state_selectors_use_exported_namespace(self) -> None:
        for name, uid, expr in expressions():
            for metric, labels in SELECTOR.findall(expr):
                if not BARE_NAMESPACE.search(labels):
                    continue
                twin = metric + "{" + BARE_NAMESPACE.sub("exported_namespace=", labels) + "}"
                with self.subTest(file=name, rule=uid, selector=f"{metric}{{{labels}}}"):
                    self.assertIn(twin, expr, "namespace= on a kube_* series matches kube-state-metrics' own namespace")


if __name__ == "__main__":
    unittest.main()
