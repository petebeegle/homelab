from __future__ import annotations

import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]
MODULE_PATH = REPO_ROOT / "tools/policy/check_secret_manifests.py"

PLAINTEXT = """---
apiVersion: v1
kind: Secret
metadata:
  name: app
stringData:
  password: hunter2
"""

ENCRYPTED = """apiVersion: v1
kind: Secret
metadata:
  name: app
data:
  password: ENC[AES256_GCM,data:abc,type:str]
sops:
  version: 3.9.0
"""

SERVICE_ACCOUNT_TOKEN = """---
apiVersion: v1
kind: Secret
metadata:
  name: runner-token
  annotations:
    kubernetes.io/service-account.name: runner
type: kubernetes.io/service-account-token
"""

OTHER_KINDS = """---
apiVersion: v1
kind: ConfigMap
metadata:
  name: app
data:
  key: value
---
apiVersion: onepassword.com/v1
kind: OnePasswordItem
metadata:
  name: app-onepassword
spec:
  itemPath: vaults/x/items/y
"""


class SecretManifestPolicyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        spec = importlib.util.spec_from_file_location("check_secret_manifests", MODULE_PATH)
        if spec is None or spec.loader is None:
            raise RuntimeError("could not load the Secret manifest check")
        cls.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.module)

    def check(self, text: str) -> list[str]:
        return self.module.check_text(Path("example.yaml"), text)

    def test_a_secret_with_values_is_rejected(self) -> None:
        errors = self.check(PLAINTEXT)
        self.assertEqual(len(errors), 1)
        self.assertIn("example.yaml", errors[0])
        self.assertIn("Secret/app", errors[0])
        self.assertNotIn("hunter2", errors[0])

    def test_an_encrypted_secret_is_rejected_too(self) -> None:
        self.assertEqual(len(self.check(ENCRYPTED)), 1)

    def test_a_service_account_token_without_values_is_allowed(self) -> None:
        self.assertEqual(self.check(SERVICE_ACCOUNT_TOKEN), [])

    def test_a_service_account_token_with_values_is_rejected(self) -> None:
        self.assertEqual(len(self.check(SERVICE_ACCOUNT_TOKEN + "data:\n  token: abc\n")), 1)

    def test_other_kinds_are_ignored(self) -> None:
        self.assertEqual(self.check(OTHER_KINDS), [])

    def test_the_repository_commits_no_secret_values(self) -> None:
        result = subprocess.run(
            ["python3", str(MODULE_PATH)], cwd=REPO_ROOT, capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_the_command_fails_on_a_committed_secret(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / "secret.yaml").write_text(PLAINTEXT, encoding="utf-8")
            subprocess.run(["git", "add", "secret.yaml"], cwd=root, check=True)
            result = subprocess.run(
                ["python3", str(MODULE_PATH), "--root", str(root)], capture_output=True, text=True
            )
        self.assertEqual(result.returncode, 1)
        self.assertIn("secret.yaml", result.stderr)
        self.assertNotIn("hunter2", result.stdout + result.stderr)

    def test_the_guard_also_sees_a_new_untracked_secret(self) -> None:
        # The agent hooks run before the first commit, so a new file is not tracked yet.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            (root / "new").mkdir()
            (root / "new" / "app.yaml").write_text(PLAINTEXT, encoding="utf-8")
            tracked_only = subprocess.run(
                ["python3", str(MODULE_PATH), "--root", str(root)], capture_output=True, text=True
            )
            with_untracked = subprocess.run(
                ["python3", str(MODULE_PATH), "--root", str(root), "--include-untracked"],
                capture_output=True,
                text=True,
            )
        self.assertEqual(tracked_only.returncode, 0)
        self.assertEqual(with_untracked.returncode, 1)
        self.assertIn("new/app.yaml", with_untracked.stderr)


if __name__ == "__main__":
    unittest.main()
