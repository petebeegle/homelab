"""Renovate runs under the `restricted` Pod Security Standard.

Its pod holds a GitHub token that can push to this repository and runs an
allowed post-upgrade script, so it gets the tightest profile: a non-root user,
no privilege escalation, no capabilities and the runtime's default seccomp
profile, with the namespace enforcing that so a later values change can't
quietly loosen it.

The chart renders the pod at deploy time, so this reads the HelmRelease values
from `kubectl kustomize` output (normalized indentation) rather than the pod.
"""

from __future__ import annotations

import re
import subprocess
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
APP = "kubernetes/apps/renovate"


def documents(text: str) -> list[str]:
    return [doc for doc in re.split(r"(?m)^---\s*$", text) if doc.strip()]


def block(text: str, header: str) -> str:
    """The lines under `header` (an exact line) that are indented deeper than it."""
    lines = text.splitlines()
    if header not in lines:
        return ""
    start = lines.index(header)
    indent = len(header) - len(header.lstrip())
    body = []
    for line in lines[start + 1 :]:
        if line.strip() and len(line) - len(line.lstrip()) <= indent:
            break
        body.append(line)
    return "\n".join(body)


class RenovatePodSecurityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        result = subprocess.run(["kubectl", "kustomize", APP], cwd=REPO_ROOT, capture_output=True, text=True)
        assert result.returncode == 0, result.stderr
        docs = documents(result.stdout)
        cls.namespace = next(d for d in docs if re.search(r"(?m)^kind: Namespace$", d))
        cls.release = next(d for d in docs if re.search(r"(?m)^kind: HelmRelease$", d))

    def test_namespace_enforces_restricted(self) -> None:
        self.assertRegex(self.namespace, r"(?m)^    pod-security\.kubernetes\.io/enforce: restricted$")

    def test_pod_runs_as_non_root_with_default_seccomp(self) -> None:
        pod = block(self.release, "    securityContext:")
        self.assertRegex(pod, r"(?m)^      runAsNonRoot: true$")
        self.assertRegex(pod, r"(?m)^        type: RuntimeDefault$")

    def test_container_cannot_escalate_and_drops_all_capabilities(self) -> None:
        container = block(block(self.release, "    renovate:"), "      securityContext:")
        self.assertRegex(container, r"(?m)^        allowPrivilegeEscalation: false$")
        self.assertRegex(container, r"(?m)^          - ALL$")


if __name__ == "__main__":
    unittest.main()
