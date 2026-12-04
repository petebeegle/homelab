from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]
POLICY_ROOT = REPO_ROOT / "tools" / "policy"
if str(POLICY_ROOT) not in sys.path:
    sys.path.insert(0, str(POLICY_ROOT))

import check_mcp_config_consistency


PINNED = {
    "kubernetes": "kubernetes-mcp-server@1.2.3",
    "terraform": "terraform-mcp-server@0.13.0",
    "context7": "@upstash/context7-mcp@4.7.3",
}


KUBERNETES_CONFIG_ARGS = ["--config", ".mcp/kubernetes.toml"]
DENY_SECRETS = 'denied_resources = [{ group = "", version = "v1", kind = "Secret" }]\n'


class McpConfigConsistencyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="mcp-config-")
        self.root = Path(self.temp_dir.name)
        self.write(PINNED)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def write(
        self,
        packages: dict[str, str],
        *,
        codex_only: dict[str, str] | None = None,
        top_level: dict | None = None,
        kubernetes_extra: list[str] | None = None,
        kubernetes_toml: str | None = DENY_SECRETS,
    ) -> None:
        extra = KUBERNETES_CONFIG_ARGS if kubernetes_extra is None else kubernetes_extra

        def args(name: str, package: str) -> list[str]:
            return ["-y", package, *(extra if name == "kubernetes" else [])]

        servers = {name: {"type": "stdio", "command": "npx", "args": args(name, package)} for name, package in packages.items()}
        mcp = {"mcpServers": servers, **(top_level or {})}
        (self.root / ".mcp.json").write_text(json.dumps(mcp, indent=2), encoding="utf-8")
        lines = []
        for name, package in {**packages, **(codex_only or {})}.items():
            lines += [f"[mcp_servers.{name}]", 'command = "npx"', f"args = {json.dumps(args(name, package))}", ""]
        config = self.root / ".mcp" / "kubernetes.toml"
        config.parent.mkdir(exist_ok=True)
        if kubernetes_toml is None:
            config.unlink(missing_ok=True)
        else:
            config.write_text(kubernetes_toml, encoding="utf-8")
        (self.root / ".codex").mkdir(exist_ok=True)
        (self.root / ".codex" / "config.toml").write_text("\n".join(lines), encoding="utf-8")

    def issues(self) -> list[str]:
        return [str(issue) for issue in check_mcp_config_consistency.check(self.root).issues]

    def assertReported(self, text: str) -> None:
        issues = self.issues()
        self.assertTrue(any(text in issue for issue in issues), f"expected an issue containing {text!r}, got {issues}")

    def test_accepts_pinned_matching_configs(self) -> None:
        self.assertEqual(self.issues(), [])

    def test_reports_a_kubernetes_server_without_a_config_file(self) -> None:
        self.write(PINNED, kubernetes_extra=[])
        self.assertReported("kubernetes: no --config file")

    def test_reports_a_missing_kubernetes_config_file(self) -> None:
        self.write(PINNED, kubernetes_toml=None)
        self.assertReported("kubernetes: config file .mcp/kubernetes.toml does not exist")

    def test_reports_a_kubernetes_config_that_does_not_deny_secrets(self) -> None:
        self.write(PINNED, kubernetes_toml='denied_resources = [{ group = "", version = "v1", kind = "ConfigMap" }]\n')
        self.assertReported("kubernetes: .mcp/kubernetes.toml must deny v1 Secret")

    def test_accepts_a_config_flag_written_with_equals(self) -> None:
        self.write(PINNED, kubernetes_extra=["--config=.mcp/kubernetes.toml"])
        self.assertEqual(self.issues(), [])

    def test_accepts_a_pinned_codex_only_server(self) -> None:
        self.write(PINNED, codex_only={"playwright": "@playwright/mcp@0.0.86"})
        self.assertEqual(self.issues(), [])

    def test_reports_latest_tag(self) -> None:
        self.write({**PINNED, "kubernetes": "kubernetes-mcp-server@latest"})
        self.assertReported("kubernetes: kubernetes-mcp-server@latest is not pinned")

    def test_reports_missing_version(self) -> None:
        self.write({**PINNED, "context7": "@upstash/context7-mcp"})
        self.assertReported("context7: @upstash/context7-mcp is not pinned")

    def test_reports_version_ranges(self) -> None:
        for spec in ("^0.13.0", "~0.13.0", ">=0.13.0", "0.13", "0.x", "*"):
            with self.subTest(spec=spec):
                self.write({**PINNED, "terraform": f"terraform-mcp-server@{spec}"})
                self.assertReported(f"terraform: terraform-mcp-server@{spec} is not pinned")

    def test_reports_unpinned_codex_only_server(self) -> None:
        self.write(PINNED, codex_only={"playwright": "@playwright/mcp@latest"})
        self.assertReported("playwright: @playwright/mcp@latest is not pinned")

    def test_reports_server_outside_mcp_servers(self) -> None:
        stray = {"context7": {"command": "npx", "args": ["-y", PINNED["context7"]]}}
        self.write({k: v for k, v in PINNED.items() if k != "context7"}, codex_only={"context7": PINNED["context7"]}, top_level=stray)
        self.assertReported(".mcp.json: top-level key context7 is outside mcpServers")
        self.assertReported(".mcp.json is missing core server context7")

    def test_reports_version_drift_between_configs(self) -> None:
        self.write(PINNED)
        codex = self.root / ".codex" / "config.toml"
        codex.write_text(codex.read_text(encoding="utf-8").replace("@4.7.3", "@4.7.2"), encoding="utf-8")
        self.assertReported("context7: args differs")

    def test_repository_configs_pass(self) -> None:
        result = check_mcp_config_consistency.check(REPO_ROOT)
        self.assertTrue(result.ok, result.issues)


if __name__ == "__main__":
    unittest.main()
