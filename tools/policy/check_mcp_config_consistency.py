#!/usr/bin/env python3
"""Validate shared MCP server config consistency.

The core servers must be configured identically for Claude Code (.mcp.json) and
Codex (.codex/config.toml), every server must live where its client reads it,
and every npx-launched package must be pinned to an exact version so a session
never runs unreviewed code. There is one Kubernetes server per cluster. Each
names its own cluster's kubeconfig, because ~/.kube/config has no context, and
loads a config file that denies Secrets; production's is also read-only. Codex may carry extra servers (for example
playwright) that .mcp.json lacks.
"""

from __future__ import annotations

import re
import shlex
import sys
import tomllib
from pathlib import Path
from typing import Any

TOOLS_LIB = Path(__file__).resolve().parents[2] / "tools" / "lib"
if str(TOOLS_LIB) not in sys.path:
    sys.path.insert(0, str(TOOLS_LIB))

from homelab_tools.jsonio import read_json
from homelab_tools.reporting import CheckResult


ROOT = Path(__file__).resolve().parents[2]
KUBERNETES_SERVERS = {"kubernetes-development": "development", "kubernetes-production": "production"}
CORE_SERVERS = (*KUBERNETES_SERVERS, "terraform", "context7")
EXACT_VERSION = re.compile(r"^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")
NPX_OPTIONS_WITH_VALUE = ("-p", "--package", "-c", "--call")


def main() -> int:
    result = check(ROOT)
    if not result.ok:
        result.print()
    return result.exit_code()


def check(root: Path) -> CheckResult:
    result = CheckResult("MCP config consistency check failed:")
    mcp_data = read_json(root / ".mcp.json")
    for key in mcp_data:
        if key != "mcpServers":
            result.add(f".mcp.json: top-level key {key} is outside mcpServers; Claude Code ignores it")
    mcp_json = mcp_data.get("mcpServers", {})
    codex_toml = load_codex_toml(root / ".codex" / "config.toml")

    for server in CORE_SERVERS:
        if server not in mcp_json:
            result.add(f".mcp.json is missing core server {server}")
        if server not in codex_toml:
            result.add(f".codex/config.toml is missing core server {server}")
        if server in mcp_json and server in codex_toml:
            for field in ("command", "args"):
                if mcp_json[server].get(field) != codex_toml[server].get(field):
                    result.add(f"{server}: {field} differs between .mcp.json and .codex/config.toml")

    for source, servers in ((".mcp.json", mcp_json), (".codex/config.toml", codex_toml)):
        for server, config in servers.items():
            for issue in unpinned(server, config):
                result.add(f"{source}: {issue}")
        for server, cluster in KUBERNETES_SERVERS.items():
            if server in servers:
                for issue in kubernetes_issues(root, server, cluster, servers[server]):
                    result.add(f"{source}: {issue}")
    return result


def kubernetes_issues(root: Path, server: str, cluster: str, config: dict[str, Any]) -> list[str]:
    """The server runs through `npx -c`, whose shell expands $HOME in both
    clients. Its config file must deny Secrets, so no tool, read or list, can
    return Secret values to an agent."""
    command = shlex.split(option_value(config.get("args", []), "-c") or "")
    issues = []
    kubeconfig = f"$HOME/.kube/homelab-{cluster}.config"
    if f"KUBECONFIG={kubeconfig}" not in command:
        issues.append(f"{server}: must set KUBECONFIG to {kubeconfig}")
    path = option_value(command, "--config")
    if path is None:
        return [*issues, f"{server}: no --config file; it must point at a file that denies v1 Secret"]
    file = root / path
    if not file.is_file():
        return [*issues, f"{server}: config file {path} does not exist"]
    settings = tomllib.loads(file.read_text(encoding="utf-8"))
    if not any(
        isinstance(entry, dict) and (entry.get("group"), entry.get("version"), entry.get("kind")) == ("", "v1", "Secret")
        for entry in settings.get("denied_resources", [])
    ):
        issues.append(f"{server}: {path} must deny v1 Secret in denied_resources")
    if cluster == "production" and settings.get("read_only") is not True:
        issues.append(f"{server}: {path} must set read_only = true; production changes go through Git")
    return issues


def option_value(args: list[str], option: str) -> str | None:
    iterator = iter(args)
    for arg in iterator:
        if arg == option:
            return next(iterator, None)
        if arg.startswith(option + "="):
            return arg.split("=", 1)[1]
    return None


def unpinned(server: str, config: dict[str, Any]) -> list[str]:
    if Path(str(config.get("command", ""))).name != "npx":
        return []
    package = npx_package(config.get("args", []))
    if package is None:
        return [f"{server}: no npx package found in args"]
    if not EXACT_VERSION.match(package_version(package)):
        return [f"{server}: {package} is not pinned to an exact version"]
    return []


def npx_package(args: list[str]) -> str | None:
    """The package npx runs: the --package value, else the first positional argument."""
    iterator = iter(args)
    for arg in iterator:
        if arg in ("-p", "--package"):
            return next(iterator, None)
        if arg.startswith("--package="):
            return arg.split("=", 1)[1]
        if arg in NPX_OPTIONS_WITH_VALUE:
            next(iterator, None)
            continue
        if not arg.startswith("-"):
            return arg
    return None


def package_version(package: str) -> str:
    name_end = package.find("@", 1)
    return "" if name_end == -1 else package[name_end + 1 :]


def load_codex_toml(path: Path) -> dict[str, dict[str, Any]]:
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    servers = data.get("mcp_servers", {})
    if not isinstance(servers, dict):
        return {}
    return servers


if __name__ == "__main__":
    raise SystemExit(main())
