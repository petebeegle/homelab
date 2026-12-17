"""The dev box: the repo's devcontainer, always on as one pod in production, driven through
Claude Code Remote Control (docs/runbooks/devbox.md).

It lives in production for the same reason as the CI runner: it tests development from outside.
It is fenced the same way: no production credentials, the development `dev-runner` kubeconfig
only, and default-deny egress.
"""
from __future__ import annotations

import importlib.util
import json
import re
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]
APP = REPO_ROOT / "kubernetes" / "apps" / "devbox"
PROD = REPO_ROOT / "kubernetes" / "clusters" / "production"
DEVCONTAINER = REPO_ROOT / ".devcontainer" / "devcontainer.json"
DOCKERFILE = REPO_ROOT / "tools" / "devbox" / "Dockerfile"
ENTRYPOINT = REPO_ROOT / "tools" / "devbox" / "entrypoint.sh"
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "devbox-image.yml"
BROWSER_PACKAGE = REPO_ROOT / "tests" / "browser" / "package.json"
PROD_VAULT = "ydtsmbjna24k5of6ga23boczuu"  # "cluster production"
DEV_API = "192.168.30.170/32"
DEV_GATEWAY = "192.168.30.225/32"


def read(path: Path) -> str:
    assert path.exists(), f"missing: {path.relative_to(REPO_ROOT)}"
    return path.read_text(encoding="utf-8")


def load_renderer():
    path = REPO_ROOT / "tools" / "devbox" / "render_devcontainer.py"
    spec = importlib.util.spec_from_file_location("render_devcontainer", path)
    assert spec and spec.loader, f"cannot load {path}"
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RenderDevcontainerTest(unittest.TestCase):
    """The image is built from the repo's own devcontainer, minus docker-in-docker."""

    def setUp(self) -> None:
        self.render = load_renderer()

    def test_parses_jsonc_comments_and_trailing_commas(self) -> None:
        text = '{\n  // a comment\n  "a": "http://x/y", /* block */ "b": [1, 2,],\n}\n'
        self.assertEqual(self.render.loads_jsonc(text), {"a": "http://x/y", "b": [1, 2]})

    def test_drops_docker_in_docker_and_pre_commit_and_keeps_every_other_feature(self) -> None:
        source = self.render.loads_jsonc(read(DEVCONTAINER))
        rendered = self.render.devbox_config(source)
        dropped = ("docker-in-docker", "features/pre-commit")
        for name in dropped:
            self.assertFalse(any(name in ref for ref in rendered["features"]), name)
        expected = {
            ref: opts for ref, opts in source["features"].items() if not any(name in ref for name in dropped)
        }
        self.assertEqual(rendered["features"], expected)
        self.assertEqual(rendered["build"], source["build"])

    def test_drops_lifecycle_commands_the_pod_does_not_run(self) -> None:
        rendered = self.render.devbox_config(self.render.loads_jsonc(read(DEVCONTAINER)))
        for key in ("postStartCommand", "postCreateCommand", "postAttachCommand", "forwardPorts"):
            self.assertNotIn(key, rendered)

    def test_writes_next_to_the_source_so_relative_paths_resolve(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "devcontainer.json"
            source.write_text(read(DEVCONTAINER), encoding="utf-8")
            out = self.render.write(source)
            self.assertEqual(out.parent, source.parent)
            self.assertIn("features", json.loads(out.read_text(encoding="utf-8")))


class ImageTest(unittest.TestCase):
    def test_playwright_matches_the_browser_tests(self) -> None:
        pinned = re.search(r"(?m)^ARG PLAYWRIGHT_VERSION=(\S+)$", read(DOCKERFILE))
        self.assertIsNotNone(pinned)
        package = json.loads(read(BROWSER_PACKAGE))["devDependencies"]["@playwright/test"]
        self.assertEqual(pinned.group(1), package)

    def test_claude_code_is_pinned_and_does_not_update_itself(self) -> None:
        text = read(DOCKERFILE)
        self.assertRegex(text, r"(?m)^ARG CLAUDE_CODE_VERSION=\d+\.\d+\.\d+$")
        self.assertIn("@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}", text)
        self.assertRegex(text, r"(?m)^ENV DISABLE_AUTOUPDATER=1$")

    def test_installs_a_pinned_pre_commit_in_place_of_the_feature(self) -> None:
        # The pre-commit feature installs the newest pipx, which refuses its own shared
        # /usr/local/py-utils, so the image installs pre-commit itself.
        text = read(DOCKERFILE)
        self.assertRegex(text, r"(?m)^ARG PRE_COMMIT_VERSION=\d+\.\d+\.\d+$")
        self.assertIn("pre-commit==${PRE_COMMIT_VERSION}", text)
        self.assertIn("pre-commit --version", read(WORKFLOW))

    def test_takes_chromium_from_the_playwright_image_not_its_cdn(self) -> None:
        # The CDN download stalled a build for over half an hour; the runner image already uses
        # this image, so the browsers come from the same place.
        text = read(DOCKERFILE)
        self.assertRegex(text, r"(?m)^FROM mcr\.microsoft\.com/playwright:v\$\{PLAYWRIGHT_VERSION\}-noble AS playwright$")
        self.assertIn("COPY --from=playwright /ms-playwright /ms-playwright", text)
        self.assertNotRegex(text, r"playwright@\$\{PLAYWRIGHT_VERSION\}\" install (--with-deps )?chromium")
        self.assertRegex(read(WORKFLOW), r"(?m)^    timeout-minutes: \d+$")

    def test_runs_as_a_non_root_user(self) -> None:
        users = re.findall(r"(?m)^USER (\S+)\s*$", read(DOCKERFILE))
        self.assertTrue(users)
        self.assertNotIn(users[-1], ("root", "0"))

    def test_workflow_builds_on_github_hosted_runners_and_pushes_only_off_prs(self) -> None:
        text = read(WORKFLOW)
        # Not the in-cluster homelab-dev runner: building the dev box must not need the cluster.
        self.assertEqual(re.findall(r"(?m)^    runs-on: (\S+)$", text), ["ubuntu-latest"])
        for path in (".devcontainer/**", "tools/devbox/**"):
            self.assertIn(path, text)
        steps = re.split(r"\n      - name: ", text)
        for step in steps:
            if "docker push" in step or "docker/login-action" in step:
                self.assertIn("if: github.event_name != 'pull_request'", step)
        self.assertLess(text.index("claude --version"), text.index("docker push"))


class ProductionActivationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.flux = read(PROD / "apps" / "devbox.yaml")

    def test_production_activates_the_devbox_in_its_own_kustomization(self) -> None:
        self.assertRegex(read(PROD / "apps" / "kustomization.yaml"), r"(?m)^  - devbox\.yaml$")
        self.assertIn("name: app-devbox", self.flux)
        self.assertIn("path: ./kubernetes/apps/devbox", self.flux)
        self.assertRegex(self.flux, r"(?s)dependsOn:.*- name: onepassword-operator")
        self.assertRegex(self.flux, r"(?s)dependsOn:.*- name: nfs-csi")

    def test_stays_suspended_until_the_image_is_pinned_by_digest(self) -> None:
        # Merging a manifest that pulls a moving tag would roll the pod under a running session.
        image = re.search(r"(?m)^\s+image: (\S+)$", read(APP / "deployment.yaml")).group(1)
        pinned = re.fullmatch(r"ghcr\.io/petebeegle/homelab-devbox:latest@sha256:[0-9a-f]{64}", image)
        if not pinned:
            self.assertRegex(self.flux, r"(?m)^  suspend: true$", "unpinned image: keep app-devbox suspended")


class DevboxPodTest(unittest.TestCase):
    def setUp(self) -> None:
        self.deployment = read(APP / "deployment.yaml")

    def test_one_pod_replaced_not_overlapped(self) -> None:
        self.assertRegex(self.deployment, r"(?m)^  replicas: 1$")
        self.assertRegex(self.deployment, r"(?m)^    type: Recreate$")

    def test_has_no_production_credentials(self) -> None:
        self.assertRegex(self.deployment, r"(?m)^      automountServiceAccountToken: false$")
        self.assertNotIn("serviceAccountName:", self.deployment)
        for path in APP.glob("*.yaml"):
            self.assertNotRegex(read(path), r"(?m)^kind: (Cluster)?Role(Binding)?$", f"{path.name} grants RBAC")
        items = re.findall(r"(?m)^  itemPath: \"vaults/[a-z0-9]+/items/(\S+)\"$", read(APP / "onepassword-items.yaml"))
        self.assertEqual(items, ["dev-runner-kubeconfig"])
        self.assertIn(f"vaults/{PROD_VAULT}/items/dev-runner-kubeconfig", read(APP / "onepassword-items.yaml"))

    def test_runs_unprivileged(self) -> None:
        self.assertRegex(self.deployment, r"(?m)^        runAsNonRoot: true$")
        self.assertRegex(self.deployment, r"(?m)^            allowPrivilegeEscalation: false$")
        self.assertNotIn("privileged: true", self.deployment)
        self.assertRegex(read(APP / "namespace.yaml"), r"pod-security\.kubernetes\.io/enforce: baseline")

    def test_mounts_the_dev_runner_kubeconfig_readable_by_the_user(self) -> None:
        uid = re.search(r"(?m)^        runAsUser: (\d+)$", self.deployment).group(1)
        self.assertRegex(self.deployment, rf"(?m)^        fsGroup: {uid}$")
        self.assertRegex(self.deployment, r"(?m)^            secretName: dev-runner-kubeconfig$")
        self.assertRegex(self.deployment, r"(?m)^            defaultMode: 0440$")

    def test_keeps_home_and_workspace_on_nfs(self) -> None:
        pvc = read(APP / "pvc.yaml")
        self.assertRegex(pvc, r"(?m)^  storageClassName: nfs-csi-storage$")
        self.assertRegex(self.deployment, r"(?m)^              mountPath: /home/vscode$")
        self.assertRegex(self.deployment, r"(?m)^              mountPath: /workspaces$")

    def test_main_process_has_a_tty_for_remote_control(self) -> None:
        self.assertRegex(self.deployment, r"(?m)^          tty: true$")
        self.assertRegex(self.deployment, r"(?m)^          stdin: true$")
        self.assertIn("claude remote-control", read(ENTRYPOINT))


class NetworkPolicyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.policy = read(APP / "network-policy.yaml")

    def test_default_deny_both_ways(self) -> None:
        self.assertRegex(self.policy, r"(?m)^    egress: true$")
        self.assertRegex(self.policy, r"(?m)^    ingress: true$")
        self.assertNotRegex(self.policy, r"(?m)^  ingress:")

    def test_reaches_anthropic_github_and_development_only(self) -> None:
        for host in ("api.anthropic.com", "claude.ai", "platform.claude.com", "github.com", "registry.npmjs.org"):
            self.assertIn(f'matchName: "{host}"', self.policy)
        for cidr in (DEV_API, DEV_GATEWAY):
            self.assertIn(cidr, self.policy)
        cidrs = set(re.findall(r"(?m)^\s+- (\d+\.\d+\.\d+\.\d+/\d+)$", self.policy))
        self.assertEqual(cidrs, {DEV_API, DEV_GATEWAY}, "no production, NAS or other LAN addresses")
        self.assertNotIn("toEntities", self.policy)


if __name__ == "__main__":
    unittest.main()
