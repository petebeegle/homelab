from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]
FILES = [
    "tools/terraform/operator_files.sh",
    "tools/terraform/state_keys.sh",
    ".codex/scripts/run_grafana_mcp.sh",
]

# Plays `terraform -chdir=<dir> output -raw <name>`: prints $FAKE_OUT_<root>_<name> when set,
# exits 1 when it is unset, and logs the call with whether the S3 keys were in its environment.
FAKE_TERRAFORM = r"""#!/usr/bin/env bash
dir="${1#-chdir=}"; root="$(basename "$dir")"; name="$4"
echo "terraform $root $2 $3 $name keys=${AWS_ACCESS_KEY_ID:+set}" >> "$FAKE_LOG"
var="FAKE_OUT_${root}_${name}"
[ -n "${!var+x}" ] || exit 1
printf '%s' "${!var}"
"""

# Plays `op read <ref>`: logs it, answers the two S3 key references unless $FAKE_OP_FAIL is set.
FAKE_OP = r"""#!/usr/bin/env bash
echo "op $*" >> "$FAKE_LOG"
[ -z "$FAKE_OP_FAIL" ] || exit 1
case "$2" in
  "op://terraform/Terraform state S3/username") echo AKFROMOP ;;
  "op://terraform/Terraform state S3/credential") echo SKFROMOP ;;
  *) exit 1 ;;
esac
"""

FAKE_UVX = r"""#!/usr/bin/env bash
echo "uvx $* token=$GRAFANA_SERVICE_ACCOUNT_TOKEN" >> "$FAKE_LOG"
"""


class Harness(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.repo = self.tmp / "repo"
        for relative in FILES:
            target = self.repo / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(REPO_ROOT / relative, target)
        for root in ("development", "production", "external/grafana"):
            (self.repo / "terraform" / root).mkdir(parents=True, exist_ok=True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        for name, body in (("terraform", FAKE_TERRAFORM), ("op", FAKE_OP), ("uvx", FAKE_UVX)):
            (bin_dir / name).write_text(body, encoding="utf-8")
            (bin_dir / name).chmod(0o755)
        self.log = self.tmp / "log"
        self.log.touch()
        self.env = {
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "HOME": str(self.home),
            "FAKE_LOG": str(self.log),
        }

    def run_script(self, relative: str, **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", str(self.repo / relative)],
            env={**self.env, **env},
            capture_output=True,
            text=True,
        )

    def outputs(self, **overrides: str) -> dict[str, str]:
        values = {
            "FAKE_OUT_development_kubeconfig": "dev-kube",
            "FAKE_OUT_development_talosconfig": "dev-talos",
            "FAKE_OUT_production_kubeconfig": "prod-kube",
            "FAKE_OUT_production_talosconfig": "prod-talos",
        }
        values.update(overrides)
        return values


class OperatorFilesTest(Harness):
    SCRIPT = "tools/terraform/operator_files.sh"

    def test_writes_both_clusters_configs_from_the_bucket_state(self) -> None:
        result = self.run_script(self.SCRIPT, **self.outputs())
        self.assertEqual(result.returncode, 0, result.stderr)
        for path, content in (
            (".kube/homelab-development.config", "dev-kube"),
            (".talos/homelab-development.config", "dev-talos"),
            (".kube/homelab-production.config", "prod-kube"),
            (".talos/homelab-production.config", "prod-talos"),
        ):
            with self.subTest(path=path):
                self.assertEqual((self.home / path).read_text(), content)
                self.assertEqual((self.home / path).stat().st_mode & 0o777, 0o600)
        self.assertNotIn("dev-kube", result.stdout + result.stderr)

    def test_an_empty_output_never_replaces_a_working_file(self) -> None:
        # The regression: poststart read a deleted local state, got "", and emptied all four files.
        existing = self.home / ".kube" / "homelab-production.config"
        existing.parent.mkdir()
        existing.write_text("working")
        result = self.run_script(self.SCRIPT, **self.outputs(FAKE_OUT_production_kubeconfig=""))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(existing.read_text(), "working")
        self.assertIn("production kubeconfig", result.stderr)
        self.assertEqual((self.home / ".talos/homelab-production.config").read_text(), "prod-talos")

    def test_a_failed_output_leaves_the_file_and_no_temp_file(self) -> None:
        values = self.outputs()
        del values["FAKE_OUT_development_talosconfig"]
        result = self.run_script(self.SCRIPT, **values)
        self.assertEqual(result.returncode, 1)
        self.assertFalse((self.home / ".talos/homelab-development.config").exists())
        self.assertEqual([p.name for p in (self.home / ".talos").iterdir()], ["homelab-production.config"])

    def test_reads_the_keys_from_1password_when_they_are_not_set(self) -> None:
        result = self.run_script(self.SCRIPT, **self.outputs())
        self.assertEqual(result.returncode, 0, result.stderr)
        log = self.log.read_text()
        self.assertIn("op read op://terraform/Terraform state S3/username", log)
        self.assertNotIn("keys=\n", log)
        self.assertTrue(all(line.endswith("keys=set") for line in log.splitlines() if line.startswith("terraform")))

    def test_uses_keys_already_in_the_environment_without_1password(self) -> None:
        result = self.run_script(self.SCRIPT, AWS_ACCESS_KEY_ID="AK", AWS_SECRET_ACCESS_KEY="SK", **self.outputs())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("op read", self.log.read_text())

    def test_without_keys_it_changes_nothing(self) -> None:
        result = self.run_script(self.SCRIPT, FAKE_OP_FAIL="1", **self.outputs())
        self.assertEqual(result.returncode, 1)
        self.assertIn("S3 state keys", result.stderr)
        self.assertFalse((self.home / ".kube").exists())
        self.assertNotIn("terraform ", self.log.read_text())


class GrafanaMcpLauncherTest(Harness):
    SCRIPT = ".codex/scripts/run_grafana_mcp.sh"

    def test_reads_the_token_through_the_s3_backend(self) -> None:
        result = self.run_script(self.SCRIPT, FAKE_OUT_grafana_mcp_token="glsa_fake")
        self.assertEqual(result.returncode, 0, result.stderr)
        log = self.log.read_text()
        self.assertIn("terraform grafana output -raw mcp_token keys=set", log)
        self.assertIn("uvx mcp-grafana token=glsa_fake", log)

    def test_a_token_in_the_environment_skips_terraform(self) -> None:
        result = self.run_script(self.SCRIPT, GRAFANA_SERVICE_ACCOUNT_TOKEN="given")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("terraform ", self.log.read_text())
        self.assertIn("token=given", self.log.read_text())

    def test_an_empty_token_is_an_error(self) -> None:
        result = self.run_script(self.SCRIPT, FAKE_OUT_grafana_mcp_token="")
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("uvx", self.log.read_text())


class PoststartTest(unittest.TestCase):
    def test_poststart_never_reads_local_state(self) -> None:
        text = (REPO_ROOT / ".devcontainer" / "poststart.sh").read_text(encoding="utf-8")
        self.assertNotIn("terraform.tfstate", text)
        self.assertIn("tools/terraform/operator_files.sh", text)


if __name__ == "__main__":
    unittest.main()
