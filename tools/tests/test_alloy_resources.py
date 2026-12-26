"""Alloy has memory headroom above what its busiest node needs.

Alloy sets GOMEMLIMIT to 90% of its container limit. At a 512Mi limit that is
460.8 MiB, and the Alloy on k8s-eminent-collie (52 pods, about 64,000 log lines
an hour) sat at 474 MiB, pinned its 500m CPU from 2026-12-06 22:50Z and stopped
answering its readiness probe, so that node's logs stopped reaching Loki for 12
days. After a restart it climbed to 508 MiB within 20 minutes. A 1Gi limit
moves GOMEMLIMIT to about 922 MiB; the request stays small, so nothing more is
reserved on the nodes.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
APP = REPO_ROOT / "kubernetes/infra/monitoring/alloy/app.yaml"


def alloy_resources() -> str:
    text = APP.read_text(encoding="utf-8")
    alloy = text.split("\n    alloy:\n", 1)[1].split("\n    configReloader:\n", 1)[0]
    match = re.search(r"\n      resources:\n((?:        [^\n]*\n)+)", alloy + "\n")
    assert match, "the alloy container sets no resources"
    return match.group(1)


class AlloyResourcesTest(unittest.TestCase):
    def test_memory_limit_leaves_room_above_the_busiest_node(self) -> None:
        self.assertRegex(alloy_resources(), r"limits:\n(?:\s+[^\n]*\n)*?\s+memory: 1Gi\n")

    def test_memory_request_stays_small(self) -> None:
        self.assertRegex(alloy_resources(), r"requests:\n(?:\s+[^\n]*\n)*?\s+memory: 128Mi\n")


if __name__ == "__main__":
    unittest.main()
