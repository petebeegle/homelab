"""Loki's memberlist cluster must rejoin after a split.

On 2026-12-11 a short network blip split the gossip cluster into {read, backend}
and {write}. With memberlist's default rejoin_interval of 0 the halves never
merged again: read and backend kept loki-write-0's last heartbeat, judged the
only ingester unhealthy, and failed every query that touched recent data with
"too many unhealthy instances in the ring" for six days, until write-0 restarted.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
LOKI = REPO_ROOT / "kubernetes/infra/monitoring/loki/app.yaml"


class LokiMemberlistTest(unittest.TestCase):
    def setUp(self) -> None:
        self.values = LOKI.read_text(encoding="utf-8")

    def test_memberlist_rejoins_periodically(self) -> None:
        match = re.search(r"(?m)^      extraMemberlistConfig:\n        rejoin_interval: (\S+)$", self.values)
        self.assertIsNotNone(match, "loki.extraMemberlistConfig.rejoin_interval is not set")
        self.assertNotIn(match.group(1), {"0", "0s"})

    def test_default_join_members_are_kept(self) -> None:
        # loki.memberlistConfig replaces the chart's memberlist block, join_members included;
        # extraMemberlistConfig is merged next to it.
        self.assertNotRegex(self.values, r"(?m)^      memberlistConfig:")


if __name__ == "__main__":
    unittest.main()
