"""The otel-collector's Prometheus exporter turns Proxmox's resource attributes into labels.

Proxmox sends service.name, service.version, proxmox.cluster and proxmox.node as
resource attributes; the Grafana Proxmox alerts and dashboards select on the labels they
become. Collector 0.166 refuses to start with `resource_to_telemetry_conversion`
(feature gate exporter.prometheus.DisableResourceToTelemetryConversion), so the
exporter must use `resource_constant_labels` with every attribute included.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path


APP = Path(__file__).resolve().parents[2] / "kubernetes" / "infra" / "monitoring" / "otel-collector" / "app.yaml"


class OtelCollectorPrometheusExporterTest(unittest.TestCase):
    def setUp(self) -> None:
        self.text = APP.read_text(encoding="utf-8")

    def test_does_not_use_the_removed_conversion_option(self) -> None:
        self.assertNotRegex(self.text, r"(?m)^\s+resource_to_telemetry_conversion:")

    def test_converts_every_resource_attribute_to_a_label(self) -> None:
        self.assertRegex(self.text, r'(?m)^\s+resource_constant_labels:\n\s+included: \["\*"\]$')


if __name__ == "__main__":
    unittest.main()
