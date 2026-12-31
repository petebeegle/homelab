"""Everything that signs in to this repository names the same owner. GitHub redirects the old
address after a transfer, so a missed one keeps working until the redirect is lost."""
from __future__ import annotations

import re
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
REPOSITORY = "petebeegle-lab/homelab"
CLUSTERS = REPO_ROOT / "kubernetes" / "clusters"
APPS = REPO_ROOT / "kubernetes" / "apps"


class RepositoryOwnerTest(unittest.TestCase):
    def test_flux_sources(self) -> None:
        paths = [CLUSTERS / c / "flux-system" / "gotk-sync.yaml" for c in ("development", "production")]
        templates = sorted((CLUSTERS / "development" / "branches").glob("*-template.yaml"))
        self.assertTrue(templates)
        for path in paths + templates:
            with self.subTest(path=path.relative_to(REPO_ROOT)):
                urls = re.findall(r"(?m)^  url: (\S+)$", path.read_text(encoding="utf-8"))
                self.assertEqual(urls, [f"ssh://git@github.com/{REPOSITORY}"])

    def test_ci_runner(self) -> None:
        text = (APPS / "ci-runner" / "app.yaml").read_text(encoding="utf-8")
        self.assertRegex(text, rf"(?m)^    githubConfigUrl: https://github\.com/{REPOSITORY}$")

    def test_renovate(self) -> None:
        text = (APPS / "renovate" / "app.yaml").read_text(encoding="utf-8")
        self.assertIn(f'"repositories": ["{REPOSITORY}"]', text)


if __name__ == "__main__":
    unittest.main()
