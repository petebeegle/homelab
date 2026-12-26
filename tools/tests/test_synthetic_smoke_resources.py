"""The synthetic smoke browser gets enough CPU to render Jellyfin in time.

The test waits 10 s after DOMContentLoaded for Jellyfin's sign-in text. On the
cluster's x86-64-v2-AES VMs (no AVX2), Chromium capped at 1 CPU needed about 9 s
for it, so "jellyfin reaches the public web shell" failed in about 1 run in 6
(measured 2026-12-19 in development with the production pod's limits). At 2 CPUs
it needed about 6.3 s.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CRONJOB = REPO_ROOT / "kubernetes/apps/synthetics/cronjob.yaml"


def playwright_resources() -> str:
    text = CRONJOB.read_text(encoding="utf-8")
    container = text.split("- name: playwright\n", 1)[1]
    match = re.search(r"\n(\s+)resources:\n((?:\1\s+[^\n]*\n)+)", container)
    assert match, "the playwright container sets no resources"
    return match.group(2)


class SyntheticSmokeResourcesTest(unittest.TestCase):
    def test_browser_may_use_two_cpus(self) -> None:
        self.assertRegex(playwright_resources(), r'limits:\n(?:\s+#[^\n]*\n)*\s+cpu: "2"\n')

    def test_request_stays_small_so_the_burst_is_not_reserved(self) -> None:
        self.assertRegex(playwright_resources(), r"requests:\n\s+cpu: 250m\n")


if __name__ == "__main__":
    unittest.main()
