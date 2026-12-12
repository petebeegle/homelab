"""The development runner verifies branch deploys without being able to read Secrets."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

RBAC = Path(__file__).resolve().parents[2] / "kubernetes/apps/dev-runner/rbac.yaml"


def cluster_role_rules() -> str:
    text = RBAC.read_text(encoding="utf-8")
    for document in text.split("\n---"):
        if re.search(r"(?m)^kind: ClusterRole$", document) and re.search(r"(?m)^  name: dev-runner$", document):
            return document.split("rules:", 1)[1]
    raise AssertionError("no dev-runner ClusterRole")


class DevRunnerRbacTest(unittest.TestCase):
    def test_no_rule_grants_secrets(self) -> None:
        self.assertNotRegex(RBAC.read_text(encoding="utf-8").split("# No access to secrets.", 1)[1], r'"secrets"')

    def test_it_can_wait_for_onepassword_items(self) -> None:
        # secretRefs in a smoke profile are checked through the OnePasswordItem
        # (a vault path and a sync status, no secret values).
        rules = cluster_role_rules()
        rule = re.search(r'apiGroups: \["onepassword\.com"\]\s*\n\s*resources: \["onepassworditems"\]\s*\n\s*verbs: \[([^\]]*)\]', rules)
        self.assertIsNotNone(rule, "dev-runner cannot read onepassworditems")
        verbs = {v.strip().strip('"') for v in rule.group(1).split(",")}
        self.assertEqual(verbs, {"get", "list", "watch"})


if __name__ == "__main__":
    unittest.main()
