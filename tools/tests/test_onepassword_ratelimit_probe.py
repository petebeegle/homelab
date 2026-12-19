"""Production watches the 1Password rate limits that the operator shares.

1Password allows the account 1000 reads a day across every service account.
When that runs out, existing Secrets stay but no item can refresh until the
window resets, and nothing said so until items went not Ready a day later
(2026-12-18). A CronJob logs the operator token's own limits to Loki every 15
minutes (checking them costs no requests), and Grafana alerts on low headroom,
on rate-limited lookups and on a silent probe.
"""
from __future__ import annotations

import os
import re
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PROBE_DIR = REPO_ROOT / "kubernetes/infra/controllers/onepassword-ratelimit-probe"
SCRIPT = PROBE_DIR / "probe.sh"
CRONJOB = PROBE_DIR / "cronjob.yaml"
PRODUCTION = REPO_ROOT / "kubernetes/clusters/production/infra"
DEVELOPMENT = REPO_ROOT / "kubernetes/clusters/development/infra"
RULES = REPO_ROOT / "kubernetes/infra/monitoring/grafana/alerting/alert-rules-onepassword.yaml"

TABLE = """TYPE       ACTION        LIMIT    USED    REMAINING    RESET
token      write         100      0       100          N/A
token      read          1000     80      920          55 minutes from now
account    read_write    1000     80      920          23 hours from now
"""


def run_probe(op_script: str) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory() as bin_dir:
        fake = Path(bin_dir) / "op"
        fake.write_text("#!/usr/bin/env bash\n" + op_script, encoding="utf-8")
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        env = {"PATH": f"{bin_dir}:{os.environ['PATH']}"}
        return subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, check=False)


def rule(uid: str) -> str:
    text = RULES.read_text(encoding="utf-8")
    assert f"uid: {uid}\n" in text, f"no rule {uid}"
    return text.split(f"uid: {uid}\n", 1)[1].split("\n    - uid:", 1)[0]


class ProbeScriptTest(unittest.TestCase):
    def test_logs_one_line_per_limit(self) -> None:
        result = run_probe(f"cat <<'EOF'\n{TABLE}EOF\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(),
            [
                'OP_RATELIMIT status=ok type=token action=write limit=100 used=0 remaining=100 reset="N/A"',
                'OP_RATELIMIT status=ok type=token action=read limit=1000 used=80 remaining=920 reset="55 minutes from now"',
                'OP_RATELIMIT status=ok type=account action=read_write limit=1000 used=80 remaining=920 reset="23 hours from now"',
            ],
        )

    def test_reports_a_failed_check_and_exits_non_zero(self) -> None:
        result = run_probe('echo \'[ERROR] 2026/12/19 "no" network\' >&2\nexit 1\n')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(result.stdout.splitlines()), 1)
        self.assertRegex(result.stdout, r'^OP_RATELIMIT status=failed error="[^"\n]*network[^"\n]*"$')

    def test_an_unreadable_table_is_a_failure_not_silence(self) -> None:
        result = run_probe("echo 'something new'\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertRegex(result.stdout, r"^OP_RATELIMIT status=failed ")

    def test_never_mentions_the_token(self) -> None:
        self.assertNotIn("OP_SERVICE_ACCOUNT_TOKEN", SCRIPT.read_text(encoding="utf-8"))


class CronJobTest(unittest.TestCase):
    def setUp(self) -> None:
        self.text = CRONJOB.read_text(encoding="utf-8")

    def test_reads_the_operators_own_token(self) -> None:
        self.assertIn("namespace: onepassword-system", self.text)
        self.assertRegex(
            self.text,
            r"name: OP_SERVICE_ACCOUNT_TOKEN\n\s+valueFrom:\n\s+secretKeyRef:\n"
            r"\s+name: onepassword-service-account-token\n\s+key: token",
        )

    def test_runs_every_fifteen_minutes_with_the_label_alerts_select(self) -> None:
        self.assertIn('schedule: "*/15 * * * *"', self.text)
        self.assertIn("app: onepassword-ratelimit-probe", self.text)

    def test_pins_the_cli_image_by_digest(self) -> None:
        self.assertRegex(self.text, r"image: docker\.io/1password/op:\d+\.\d+\.\d+@sha256:[0-9a-f]{64}\n")

    def test_meets_the_restricted_pod_security_standard(self) -> None:
        for setting in (
            "automountServiceAccountToken: false",
            "runAsNonRoot: true",
            "allowPrivilegeEscalation: false",
            "readOnlyRootFilesystem: true",
            'drop: ["ALL"]',
            "type: RuntimeDefault",
        ):
            with self.subTest(setting=setting):
                self.assertIn(setting, self.text)


class WiringTest(unittest.TestCase):
    def test_only_production_deploys_the_probe(self) -> None:
        # Development has no log collection, and the account limit is shared anyway.
        self.assertIn("  - onepassword-ratelimit-probe.yaml\n", (PRODUCTION / "kustomization.yaml").read_text(encoding="utf-8"))
        flux = (PRODUCTION / "onepassword-ratelimit-probe.yaml").read_text(encoding="utf-8")
        self.assertIn("path: ./kubernetes/infra/controllers/onepassword-ratelimit-probe", flux)
        self.assertIn("- name: onepassword-operator", flux)
        self.assertNotIn("onepassword-ratelimit-probe", (DEVELOPMENT / "kustomization.yaml").read_text(encoding="utf-8"))


class AlertRuleTest(unittest.TestCase):
    def test_low_headroom_on_the_account_or_token_reads(self) -> None:
        body = rule("onepassword-rate-limit-low")
        self.assertIn('app="onepassword-ratelimit-probe"', body)
        self.assertIn('status="ok"', body)
        self.assertIn('type="account" or action="read"', body)
        self.assertIn("unwrap remaining", body)
        self.assertRegex(body, r"params: \[250\]\n\s+type: lt")

    def test_any_rate_limited_lookup(self) -> None:
        body = rule("onepassword-rate-limited")
        self.assertIn('{namespace="onepassword-system", container="onepassword-connect"} |= "rate limit exceeded"', body)
        self.assertRegex(body, r"params: \[0\]\n\s+type: gt")

    def test_a_silent_probe(self) -> None:
        body = rule("onepassword-ratelimit-probe-missing")
        self.assertIn('app="onepassword-ratelimit-probe"', body)
        self.assertIn("noDataState: Alerting", body)
        self.assertRegex(body, r"params: \[1\]\n\s+type: lt")


if __name__ == "__main__":
    unittest.main()
