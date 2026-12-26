"""The Containers Waiting alert must not count containers waiting on init containers.

While a pod's init containers run, its main containers wait with reason
`PodInitializing`. A Job whose init step runs for longer than the rule's 15
minutes, such as an orthanc agent run, kept the alert firing although nothing
was wrong. A broken init container reports its own reason (CrashLoopBackOff,
ImagePullBackOff, ...), so those must still be counted.

`kube_pod_container_status_waiting` has no `reason` label, so a `reason!=`
matcher on it matches every series: the rule's old fallback term counted every
waiting container, ContainerCreating included. Reasons can only be removed by
joining against `kube_pod_container_status_waiting_reason`.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RULES = REPO_ROOT / "kubernetes/infra/monitoring/grafana/alerting/alert-rules-kubernetes.yaml"
IGNORED = ("ContainerCreating", "PodInitializing")
STILL_COUNTED = ("CrashLoopBackOff", "ImagePullBackOff", "ErrImagePull", "CreateContainerConfigError")

WAITING = re.compile(r"\bkube_pod_container_status_waiting\{([^}]*)\}|\bkube_pod_container_status_waiting\b(?!_)")
UNLESS_REASON = re.compile(
    r"unless on \(exported_namespace, pod, container\) "
    r'\(kube_pod_container_status_waiting_reason\{reason=~"([^"]*)"\} == 1\)'
)


def container_waiting_expr() -> str:
    text = RULES.read_text(encoding="utf-8")
    rule = text.split("uid: kubernetes-container-waiting", 1)[1].split("\n    - uid:", 1)[0]
    match = re.search(r"expr: (.+)", rule)
    assert match, "kubernetes-container-waiting has no expr"
    return match.group(1)


class ContainerWaitingAlertTest(unittest.TestCase):
    def test_counts_every_waiting_container(self) -> None:
        self.assertIn("kube_pod_container_status_waiting == 1", container_waiting_expr())

    def test_no_reason_matcher_on_the_series_without_a_reason_label(self) -> None:
        for labels in WAITING.findall(container_waiting_expr()):
            self.assertNotIn("reason", labels)

    def test_ignored_reasons_are_removed_by_join(self) -> None:
        match = UNLESS_REASON.search(container_waiting_expr())
        self.assertIsNotNone(match, "ignored reasons must be removed with unless on (exported_namespace, pod, container)")
        pattern = match.group(1)
        for reason in IGNORED:
            with self.subTest(reason=reason):
                self.assertIsNotNone(re.fullmatch(pattern, reason), f"{reason} is still counted")
        for reason in STILL_COUNTED:
            with self.subTest(reason=reason):
                self.assertIsNone(re.fullmatch(pattern, reason), f"{reason} is no longer counted")


if __name__ == "__main__":
    unittest.main()
