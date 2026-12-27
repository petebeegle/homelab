"""The orthanc dashboard is provisioned, and counts runs exactly.

orthanc's counters have few increments and each series first appears already at 1.
`increase()` and `rate()` never see that first step: over the first eight runs they
reported five. The panels subtract the value at the start of the range instead (#674).
"""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

GRAFANA = Path(__file__).resolve().parents[2] / "kubernetes/infra/monitoring/grafana"
DASHBOARDS = GRAFANA / "dashboards"
# Every outcome orthanc's README lists for orthanc_runs_total.
OUTCOMES = (
    "plan", "tickets", "refinement", "summary", "question", "no_changes", "failed", "timed_out", "usage_limit", "cancelled",
)


class OrthancDashboardTest(unittest.TestCase):
    def setUp(self) -> None:
        self.dashboard = json.loads((DASHBOARDS / "orthanc-dashboard.json").read_text(encoding="utf-8"))
        self.exprs = {p["title"]: [t["expr"] for t in p["targets"]] for p in self.dashboard["panels"]}

    def test_is_provisioned(self) -> None:
        kustomization = (DASHBOARDS / "kustomization.yaml").read_text(encoding="utf-8")
        self.assertIn("- dashboard.json=orthanc-dashboard.json", kustomization)
        self.assertRegex(kustomization, r"(?m)^  - orthanc-dashboard\.yaml$")
        resource = (DASHBOARDS / "orthanc-dashboard.yaml").read_text(encoding="utf-8")
        folder = re.search(r'folderRef: "(\S+)"', resource).group(1)
        self.assertRegex((GRAFANA / "folders.yaml").read_text(encoding="utf-8"), rf"(?m)^  name: {folder}$")

    def test_no_panel_uses_increase_or_rate(self) -> None:
        for title, exprs in self.exprs.items():
            for expr in exprs:
                with self.subTest(panel=title):
                    self.assertNotRegex(expr, r"\b(increase|i?rate)\(")

    def test_every_outcome_is_counted_in_exactly_one_total(self) -> None:
        patterns = [
            re.search(r'outcome=~"([^"]+)"', self.exprs[title][0]).group(1)
            for title in ("Completed Runs", "Failed Runs", "Held / Cancelled")
        ]
        for outcome in OUTCOMES:
            with self.subTest(outcome=outcome):
                self.assertEqual(sum(bool(re.fullmatch(p, outcome)) for p in patterns), 1)

    def test_success_rate_counts_the_same_runs_as_completed(self) -> None:
        def completed(title: str) -> set[str]:
            return {p for p in re.findall(r'outcome=~"([^"]+)"', self.exprs[title][0]) if re.fullmatch(p, "plan")}

        self.assertEqual(len(completed("Completed Runs")), 1)
        self.assertEqual(completed("Success Rate"), completed("Completed Runs"))


if __name__ == "__main__":
    unittest.main()
