"""Boot the pinned Home Assistant image in Docker and play a scenario against packages.

Used by tools/home_assistant/tests to test Git-owned Home Assistant packages by behavior.
See docs/runbooks/home-assistant.md.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEPLOYMENT = REPO_ROOT / "kubernetes/apps/home-assistant/base/deployment.yaml"
COMPONENT = Path(__file__).resolve().parent / "probe_component" / "ha_probe"
CONFIGURATION = """homeassistant:
  packages: !include_dir_named packages
ha_probe:
"""
LOG_PROBLEM = re.compile(r" (ERROR|CRITICAL) ")


def pinned_image() -> str:
    match = re.search(r"image: (ghcr\.io/home-assistant/home-assistant:\S+)", DEPLOYMENT.read_text())
    if not match:
        raise RuntimeError(f"no Home Assistant image in {DEPLOYMENT}")
    return match.group(1)


def run_probe(
    packages: dict[str, str],
    segments: list[dict],
    *,
    config_dir: Path | None = None,
    image: str | None = None,
    timeout: int = 600,
) -> dict:
    if shutil.which("docker") is None:
        raise unittest.SkipTest("docker not installed")
    owned = config_dir is None
    directory = Path(tempfile.mkdtemp(prefix="ha-probe-")) if owned else Path(config_dir)
    try:
        _write_config(directory, packages, segments)
        command = [
            "docker", "run", "--rm",
            "--user", f"{os.getuid()}:{os.getgid()}",
            "--entrypoint", "python3",
            "-e", "HOME=/tmp",
            "-v", f"{directory}:/config",
            image or pinned_image(),
            "-m", "homeassistant", "--config", "/config",
        ]
        completed = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
        log_file = directory / "home-assistant.log"
        log = log_file.read_text(errors="replace") if log_file.is_file() else completed.stdout + completed.stderr
        result_file = directory / "probe_result.json"
        if completed.returncode != 0 or not result_file.is_file():
            tail = "\n".join(log.splitlines()[-40:])
            raise RuntimeError(f"Home Assistant probe failed (exit {completed.returncode}):\n{tail}")
        result = json.loads(result_file.read_text())
        if "exception" in result:
            raise RuntimeError(f"probe scenario raised {result['exception']}")
        result["errors"] = [line for line in log.splitlines() if LOG_PROBLEM.search(line)]
        return result
    finally:
        if owned:
            shutil.rmtree(directory, ignore_errors=True)


def _write_config(directory: Path, packages: dict[str, str], segments: list[dict]) -> None:
    (directory / "configuration.yaml").write_text(CONFIGURATION)
    package_dir = directory / "packages"
    shutil.rmtree(package_dir, ignore_errors=True)
    package_dir.mkdir(parents=True)
    for name, text in packages.items():
        (package_dir / name).write_text(text)
    component_dir = directory / "custom_components" / "ha_probe"
    shutil.rmtree(component_dir, ignore_errors=True)
    shutil.copytree(COMPONENT, component_dir)
    (directory / "probe_scenario.json").write_text(json.dumps({"segments": segments}))
    for stale in ("probe_result.json", "home-assistant.log"):
        (directory / stale).unlink(missing_ok=True)
