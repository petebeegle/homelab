"""Agents may auto-approve reads only; anything that can change a live system must prompt.

Git is the source of truth (AGENTS.md), so the committed Claude Code allowlist in
.claude/settings.json must never let an agent mutate a cluster, a Talos node or
Terraform state without asking first.
"""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
SETTINGS_PATH = REPO_ROOT / ".claude" / "settings.json"

# Built-in Claude Code tools that only read. Anything else outside Bash/MCP is a typo
# or a tool that writes, and must not be auto-approved here.
READ_ONLY_BUILTIN_TOOLS = {"Read", "Grep", "Glob", "WebFetch", "WebSearch"}

# MCP servers that expose tools which change live state. Their tools must be
# allowed one by one, never with a wildcard.
KUBERNETES_SERVERS = {"kubernetes-development", "kubernetes-production"}
SERVERS_WITH_WRITE_TOOLS = {*KUBERNETES_SERVERS, "grafana"}

WRITE_VERBS = {
    "add", "annotate", "apply", "clone", "cordon", "create", "delete", "drain",
    "edit", "evict", "exec", "import", "install", "label", "lifecycle", "manage",
    "patch", "pause", "push", "remove", "replace", "restart", "rollback", "run",
    "save", "scale", "set", "start", "stop", "uninstall", "unpause", "update",
    "upgrade", "upsert", "write",
}

TALOS_MUTATIONS = (
    "apply-config", "apply", "bootstrap", "edit", "patch", "reboot", "reset",
    "restart kubelet", "rollback", "rotate-ca", "shutdown", "upgrade", "upgrade-k8s",
    "wipe disk sda", "meta write 0x0a x", "meta delete 0x0a", "debug alpine",
    "service kubelet restart", "service kubelet stop", "services etcd start",
    "etcd leave", "etcd remove-member n1", "etcd forfeit-leadership", "etcd defrag",
    "etcd alarm disarm", "etcd downgrade enable", "image pull alpine",
    "image remove alpine", "conformance kubernetes", "health --run-e2e",
)

KUBECTL_MUTATIONS = (
    "apply -f x.yaml", "create ns x", "delete pod x", "edit deploy x", "patch deploy x -p {}",
    "replace -f x.yaml", "scale deploy x --replicas=0", "rollout restart deploy x",
    "exec x -- sh", "run x --image=alpine", "label ns x a=b", "annotate ns x a=b",
    "cordon n1", "drain n1", "taint nodes n1 a=b:NoSchedule", "set image deploy/x c=i",
    "create job --from=cronjob/x y",
)

FLUX_MUTATIONS = (
    "reconcile kustomization apps", "suspend kustomization apps", "resume kustomization apps",
    "delete kustomization apps", "create source git x", "bootstrap github", "install",
    "uninstall", "push artifact oci://x",
)

TERRAFORM_MUTATIONS = (
    "apply", "apply -auto-approve", "destroy", "import a.b id", "state rm a.b",
    "state mv a.b a.c", "state push x.tfstate", "force-unlock 1", "taint a.b",
    "untaint a.b", "init -migrate-state -force-copy", "init -reconfigure",
)

OTHER_MUTATIONS = (
    "helm install x y", "helm upgrade x y", "helm uninstall x", "helm rollback x",
    "cilium install", "cilium upgrade", "cilium uninstall", "cilium connectivity test",
    "cilium hubble enable", "cilium config set x y", "cilium clustermesh enable",
)

# Read-only commands the allowlist is meant to keep prompt-free.
EXPECTED_READS = (
    "talosctl get members --nodes 10.0.0.1",
    "talosctl version --nodes 10.0.0.1",
    "talosctl logs kubelet -n 10.0.0.1",
    "talosctl dmesg -n 10.0.0.1",
    "talosctl etcd status -n 10.0.0.1",
    "flux get kustomizations -A",
    "flux logs --all-namespaces",
    "terraform plan",
    "pre-commit run --all-files",
)


def mutating_commands() -> list[str]:
    commands: list[str] = []
    for sub in TALOS_MUTATIONS:
        commands += [
            f"talosctl {sub}",
            f"talosctl -n 10.0.0.1 {sub}",
            f"talosctl --nodes 10.0.0.1 {sub}",
            f"talosctl {sub} -n 10.0.0.1",
            f"talosctl --talosconfig /tmp/talosconfig -n 10.0.0.1 {sub}",
            # Read words after the mutating subcommand must not make it look like a read.
            f"talosctl -n 10.0.0.1 {sub} --file get version logs",
        ]
    for sub in KUBECTL_MUTATIONS:
        commands += [f"kubectl {sub}", f"kubectl --kubeconfig /tmp/kc {sub}", f"kubectl -n x {sub}"]
    for sub in FLUX_MUTATIONS:
        commands += [f"flux {sub}", f"flux --kubeconfig /tmp/kc {sub}"]
    for sub in TERRAFORM_MUTATIONS:
        commands += [f"terraform {sub}", f"terraform -chdir=terraform/production {sub}"]
    commands += list(OTHER_MUTATIONS)
    return commands


def bash_rule_regex(pattern: str) -> re.Pattern[str]:
    """Approximate Claude Code Bash rule matching, erring towards matching more.

    A `*` matches any text, spaces included; a trailing `:*` or ` *` is a prefix match.
    """
    if pattern.endswith(":*"):
        pattern = pattern[:-2] + "*"
    parts = [re.escape(part) for part in pattern.split("*")]
    return re.compile(".*".join(parts), re.DOTALL)


def load_allow() -> list[str]:
    settings = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    return list(settings.get("permissions", {}).get("allow", []))


class AgentPermissionsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.allow = load_allow()
        self.bash_patterns = [
            rule[len("Bash("):-1] for rule in self.allow if rule.startswith("Bash(") and rule.endswith(")")
        ]
        self.mcp_rules = [rule for rule in self.allow if rule.startswith("mcp__") or rule == "*"]

    def test_bash_is_never_allowed_wholesale(self) -> None:
        for rule in self.allow:
            with self.subTest(rule=rule):
                self.assertNotIn(rule, {"Bash", "Bash(*)", "*"})

    def test_builtin_tools_are_known_read_only_tools(self) -> None:
        for rule in self.allow:
            if rule.startswith(("Bash(", "mcp__")):
                continue
            tool = rule.split("(", 1)[0]
            with self.subTest(rule=rule):
                self.assertIn(tool, READ_ONLY_BUILTIN_TOOLS)

    def test_no_global_mcp_wildcard(self) -> None:
        for rule in self.mcp_rules:
            with self.subTest(rule=rule):
                self.assertNotIn(rule, {"*", "mcp__*", "mcp__"})
                self.assertTrue(re.fullmatch(r"mcp__[A-Za-z0-9_-]+?__.+|mcp__[A-Za-z0-9_-]+", rule))

    def test_servers_with_write_tools_have_no_wildcards(self) -> None:
        for rule in self.mcp_rules:
            server = rule.removeprefix("mcp__").split("__", 1)[0]
            if server not in SERVERS_WITH_WRITE_TOOLS:
                continue
            with self.subTest(rule=rule):
                self.assertIn("__", rule.removeprefix("mcp__"), "a bare server name allows every tool")
                self.assertNotIn("*", rule)

    def test_allowed_tools_on_write_capable_servers_are_reads(self) -> None:
        for rule in self.mcp_rules:
            server, _, tool = rule.removeprefix("mcp__").partition("__")
            if server not in SERVERS_WITH_WRITE_TOOLS:
                continue
            words = set(re.split(r"[_\-]", tool.lower()))
            with self.subTest(rule=rule):
                self.assertFalse(words & WRITE_VERBS, f"write verb in allowed tool: {sorted(words & WRITE_VERBS)}")

    def test_tools_that_fetch_a_named_object_ask_first(self) -> None:
        # resources_get returns the whole object, so it can print a Secret's
        # values; reading one should be a decision, not a default.
        for server in KUBERNETES_SERVERS:
            self.assertNotIn(f"mcp__{server}__resources_get", self.mcp_rules)

    def test_allowed_mcp_servers_are_configured(self) -> None:
        # A rule for a server that was renamed or removed silently stops matching.
        configured = json.loads((REPO_ROOT / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]
        for rule in self.mcp_rules:
            with self.subTest(rule=rule):
                self.assertIn(rule.removeprefix("mcp__").split("__", 1)[0], configured)

    def test_no_bash_rule_allows_a_mutating_command(self) -> None:
        regexes = [(pattern, bash_rule_regex(pattern)) for pattern in self.bash_patterns]
        for command in mutating_commands():
            matching = [pattern for pattern, regex in regexes if regex.fullmatch(command)]
            with self.subTest(command=command):
                self.assertEqual(matching, [], f"{command!r} is auto-approved by {matching}")

    def test_read_only_commands_stay_prompt_free(self) -> None:
        regexes = [bash_rule_regex(pattern) for pattern in self.bash_patterns]
        for command in EXPECTED_READS:
            with self.subTest(command=command):
                self.assertTrue(any(regex.fullmatch(command) for regex in regexes))

    def test_matcher_follows_claude_code_wildcard_semantics(self) -> None:
        # A `*` spans words, so a rule cannot pin a subcommand behind a leading flag.
        self.assertTrue(bash_rule_regex("talosctl -n * get *").fullmatch("talosctl -n 1.2.3.4 reboot --x get y"))
        self.assertTrue(bash_rule_regex("talosctl get:*").fullmatch("talosctl get members"))
        self.assertFalse(bash_rule_regex("talosctl get:*").fullmatch("talosctl -n 1.2.3.4 reboot"))


if __name__ == "__main__":
    unittest.main()
