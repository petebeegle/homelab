"""The orthanc dashboards are provisioned, and the runs one counts exactly.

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
APP = GRAFANA.parents[2] / "apps/orthanc/base/app.yaml"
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


class OrthancLiveDashboardTest(unittest.TestCase):
    """orthanc ships this dashboard. Grafana fetches it from the release's tag."""

    def setUp(self) -> None:
        self.app = APP.read_text(encoding="utf-8")
        self.resource = (DASHBOARDS / "orthanc-live-dashboard.yaml").read_text(encoding="utf-8")

    def test_is_provisioned(self) -> None:
        kustomization = (DASHBOARDS / "kustomization.yaml").read_text(encoding="utf-8")
        self.assertRegex(kustomization, r"(?m)^  - orthanc-live-dashboard\.yaml$")
        self.assertIn('folderRef: "orthanc"', self.resource)

    def test_comes_from_the_release_that_runs(self) -> None:
        version = re.search(r"(?m)^      chart: orthanc\n(?:      #.*\n)*      version: (\S+)$", self.app).group(1)
        self.assertIn(f"/orthanc-v{version}/charts/orthanc/dashboards/live.json", self.resource)

    def test_the_comment_on_a_new_run_links_to_it(self) -> None:
        url = re.search(r'(?m)^    liveURL: "(.*)"$', self.app).group(1)
        self.assertEqual(
            url, "https://monitoring.${cluster_domain}/d/orthanc-live/live?var-job={job}&from={from}&to=now"
        )


if __name__ == "__main__":
    unittest.main()
