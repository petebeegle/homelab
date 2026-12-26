"""Keep Renovate PRs passing CI by construction.

Each test pins a cause of a recurring red Renovate PR (docs/runbooks/renovate.md).
"""
from __future__ import annotations

import fnmatch
import json
import re
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[3]
CONFIG = REPO_ROOT / "renovate.json"
PLAYWRIGHT_PACKAGES = ("@playwright/test", "mcr.microsoft.com/playwright")
PLAYWRIGHT_FILES = (
    "tests/browser/package.json",
    "tests/smoke/package.json",
    "tests/smoke/package-lock.json",
    "kubernetes/apps/synthetics/smoke/package.json",
    "kubernetes/apps/synthetics/smoke/package-lock.json",
    "kubernetes/apps/synthetics/cronjob.yaml",
    "tools/ci/runner-image/Dockerfile",
)

PROVIDER_BLOCK = re.compile(r"(?m)^\s*(\w[\w-]*)\s*=\s*\{\s*\n\s*source\s*=\s*\"([^\"]+)\"\s*\n\s*version\s*=\s*\"([^\"]+)\"")
REQUIRED_PROVIDERS = re.compile(r"required_providers\s*\{(?P<body>.*?)\n  \}", re.S)
LOCAL_MODULE = re.compile(r"(?m)^\s*source\s*=\s*\"(\.{1,2}/[^\"]+)\"")
LOCKED = re.compile(r'provider "registry\.terraform\.io/([^"]+)" \{\s*\n\s*version\s*=\s*"([^"]+)"')


def config() -> dict:
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def required_providers(directory: Path) -> dict[str, str]:
    providers: dict[str, str] = {}
    for path in sorted(directory.glob("*.tf")):
        for block in REQUIRED_PROVIDERS.finditer(path.read_text(encoding="utf-8")):
            for _, source, version in PROVIDER_BLOCK.findall(block.group("body")):
                providers[source] = version
    return providers


def local_modules(directory: Path, seen: set[Path] | None = None) -> set[Path]:
    seen = set() if seen is None else seen
    for path in sorted(directory.glob("*.tf")):
        for source in LOCAL_MODULE.findall(path.read_text(encoding="utf-8")):
            module = (directory / source).resolve()
            if module not in seen:
                seen.add(module)
                local_modules(module, seen)
    return seen


def terraform_roots() -> list[Path]:
    return sorted(path.parent for path in (REPO_ROOT / "terraform").rglob(".terraform.lock.hcl") if ".terraform" not in path.parent.parts)


class PlaywrightTest(unittest.TestCase):
    def test_image_and_npm_package_update_in_one_group(self) -> None:
        groups = {
            rule.get("groupName")
            for rule in config().get("packageRules", [])
            for name in PLAYWRIGHT_PACKAGES
            if name in rule.get("matchPackageNames", []) and rule.get("groupName")
        }
        self.assertEqual(len(groups), 1, f"one packageRule groupName must cover {PLAYWRIGHT_PACKAGES}, found {groups}")

    def test_no_playwright_pin_is_hidden_by_ignore_paths(self) -> None:
        # config:recommended ignores **/tests/**, which hid tests/browser and tests/smoke
        # from Renovate; ignorePaths is not merged, so the repo value replaces the preset.
        ignored = config().get("ignorePaths")
        self.assertIsNotNone(ignored, "set ignorePaths; the config:recommended default ignores **/tests/**")
        for path in PLAYWRIGHT_FILES:
            self.assertTrue((REPO_ROOT / path).is_file(), path)
            for pattern in ignored:
                self.assertFalse(fnmatch.fnmatch(path, pattern), f"{path} is ignored by {pattern}")

    def test_synthetics_image_matches_its_npm_package(self) -> None:
        # The synthetics CronJob skips the browser download, so the image must carry
        # the browsers for the exact @playwright/test version it installs.
        image = re.search(
            r"image: mcr\.microsoft\.com/playwright:v(\S+?)-noble",
            (REPO_ROOT / "kubernetes/apps/synthetics/cronjob.yaml").read_text(encoding="utf-8"),
        )
        self.assertIsNotNone(image)
        for package in ("kubernetes/apps/synthetics/smoke/package.json", "tests/smoke/package.json"):
            pinned = json.loads((REPO_ROOT / package).read_text(encoding="utf-8"))["devDependencies"]["@playwright/test"]
            self.assertEqual(image.group(1), pinned, package)


class TerraformLockFileTest(unittest.TestCase):
    """Renovate updates a .terraform.lock.hcl only for a provider declared in a .tf file
    in the lock file's directory (or below it). A provider declared only in a shared
    module under terraform/modules/ gets its constraint bumped but not the root lock
    files, and `terraform init` then fails. So each root redeclares its modules' providers."""

    def test_roots_are_found(self) -> None:
        roots = {path.relative_to(REPO_ROOT).as_posix() for path in terraform_roots()}
        self.assertIn("terraform/production", roots)
        self.assertIn("terraform/development", roots)

    def test_each_root_declares_every_module_provider_at_the_same_version(self) -> None:
        for root in terraform_roots():
            declared = required_providers(root)
            for module in local_modules(root):
                if module.is_relative_to(root):
                    continue  # Renovate finds the lock file from a module below the root
                for source, version in required_providers(module).items():
                    with self.subTest(root=root.relative_to(REPO_ROOT).as_posix(), module=module.relative_to(REPO_ROOT).as_posix(), provider=source):
                        self.assertEqual(declared.get(source), version)

    def test_lock_files_match_the_exact_constraints(self) -> None:
        for root in terraform_roots():
            locked = dict(LOCKED.findall((root / ".terraform.lock.hcl").read_text(encoding="utf-8")))
            for source, version in required_providers(root).items():
                with self.subTest(root=root.relative_to(REPO_ROOT).as_posix(), provider=source):
                    self.assertEqual(locked.get(source), version)


def tracked_files() -> list[str]:
    import subprocess
    out = subprocess.run(["git", "ls-files"], cwd=REPO_ROOT, check=True, capture_output=True, text=True)
    return out.stdout.splitlines()


def python_regex(renovate: str) -> re.Pattern[str]:
    """Renovate writes JavaScript regexes: /.../ for file patterns, (?<name>) for groups."""
    if renovate.startswith("/") and renovate.endswith("/"):
        renovate = renovate[1:-1]
    return re.compile(renovate.replace("(?<", "(?P<").replace("(?P<=", "(?<=").replace("(?P<!", "(?<!"))


class CustomManagerTest(unittest.TestCase):
    def test_every_regex_manager_finds_its_version_in_a_tracked_file(self) -> None:
        # A pattern that names an ignored file (terraform.tfvars) never runs, and
        # Renovate does not say so.
        files = tracked_files()
        for manager in config().get("customManagers", []):
            patterns = [python_regex(p) for p in manager["managerFilePatterns"]]
            matched = [f for f in files if any(p.search(f) for p in patterns)]
            with self.subTest(patterns=manager["managerFilePatterns"]):
                self.assertTrue(matched, "no tracked file matches")
                for string in manager["matchStrings"]:
                    regex = python_regex(string)
                    self.assertTrue(
                        any(regex.search((REPO_ROOT / f).read_text(encoding="utf-8")) for f in matched),
                        f"no matched file contains {string}",
                    )


class TerraformDocsTest(unittest.TestCase):
    def test_every_manager_that_edits_terraform_regenerates_the_docs(self) -> None:
        # terraform-docs renders variable defaults into README.md, so a regex
        # manager bumping kubernetes_version failed pre-commit (#623).
        docs_managers = set()
        for rule in config().get("packageRules", []):
            commands = rule.get("postUpgradeTasks", {}).get("commands", [])
            if any("update-terraform-docs" in c for c in commands):
                docs_managers.update(rule.get("matchManagers", []))
        for manager in config().get("customManagers", []):
            if any("terraform/" in p for p in manager["managerFilePatterns"]):
                with self.subTest(dep=manager.get("depNameTemplate") or manager["matchStrings"][0][:40]):
                    self.assertIn("custom.regex", docs_managers)


class McpServerTest(unittest.TestCase):
    """MCP servers run through npx at a pinned version (tools/policy/check_mcp_config_consistency.py);
    a regex manager must see each pin, or it stays at its first version for good."""

    CONFIGS = (".mcp.json", ".codex/config.toml")
    PACKAGE = re.compile(r'"((?:@[\w.-]+/)?[\w.-]+)@(\d[^"]*)"')

    def test_every_pinned_server_package_is_seen_by_an_npm_regex_manager(self) -> None:
        managers = [m for m in config().get("customManagers", []) if m.get("datasourceTemplate") == "npm"]
        for name in self.CONFIGS:
            text = (REPO_ROOT / name).read_text(encoding="utf-8")
            pins = set(self.PACKAGE.findall(text))
            self.assertTrue(pins, f"{name} has no pinned npm package")
            covering = [m for m in managers if any(python_regex(p).search(name) for p in m["managerFilePatterns"])]
            self.assertTrue(covering, f"no npm regex manager matches {name}")
            found = {
                (match.group("depName"), match.group("currentValue"))
                for manager in covering
                for string in manager["matchStrings"]
                for match in python_regex(string).finditer(text)
            }
            with self.subTest(file=name):
                self.assertEqual(found, pins)

    def test_mcp_server_updates_wait_two_weeks_after_release(self) -> None:
        # A new MCP server release runs inside every agent session; give the
        # ecosystem two weeks to catch a bad or hijacked publish first.
        for name in self.CONFIGS:
            ages = [
                rule.get("minimumReleaseAge")
                for rule in config().get("packageRules", [])
                if any(fnmatch.fnmatch(name, pattern) for pattern in rule.get("matchFileNames", []))
                and "minimumReleaseAge" in rule
            ]
            with self.subTest(file=name):
                self.assertEqual(ages, ["14 days"])

    def test_mcp_server_updates_are_never_automerged(self) -> None:
        for rule in config().get("packageRules", []):
            if rule.get("automerge"):
                for name in self.CONFIGS:
                    self.assertFalse(
                        any(fnmatch.fnmatch(name, pattern) for pattern in rule.get("matchFileNames", [])),
                        f"{name} is in an automerge rule",
                    )


class TalosVersionTest(unittest.TestCase):
    def default(self, root: str) -> str | None:
        text = (REPO_ROOT / "terraform" / root / "variables.tf").read_text(encoding="utf-8")
        block = text.split('variable "talos_version" {', 1)[1].split("\n}", 1)[0]
        match = re.search(r'default\s*=\s*"([^"]+)"', block)
        return match.group(1) if match else None

    def test_both_clusters_pin_the_same_talos_version_in_git(self) -> None:
        # It was only ever set in the ignored terraform.tfvars, so a restore could not plan.
        production, development = self.default("production"), self.default("development")
        self.assertRegex(production or "", r"^v\d+\.\d+\.\d+$")
        self.assertEqual(production, development)


class KubernetesVersionTest(unittest.TestCase):
    """kubernetes_version pins the control-plane and kubelet images. Without a manager
    it sat at v1.35.0 while Flux 2.10 (#507) began requiring v1.35.2."""

    DEP = "kubernetes/kubernetes"

    def variables(self, root: str) -> str:
        return (REPO_ROOT / "terraform" / root / "variables.tf").read_text(encoding="utf-8")

    def default(self, root: str) -> str | None:
        block = self.variables(root).split('variable "kubernetes_version" {', 1)[1].split("\n}", 1)[0]
        match = re.search(r'default\s*=\s*"([^"]+)"', block)
        return match.group(1) if match else None

    def test_both_clusters_pin_the_same_kubernetes_version_in_git(self) -> None:
        production, development = self.default("production"), self.default("development")
        self.assertRegex(production or "", r"^v\d+\.\d+\.\d+$")
        self.assertEqual(production, development)

    def test_renovate_reads_the_pinned_kubernetes_version_in_both_clusters(self) -> None:
        for root in ("production", "development"):
            name = f"terraform/{root}/variables.tf"
            found = {
                match.group("currentValue")
                for manager in config().get("customManagers", [])
                if manager.get("depNameTemplate") == self.DEP
                and any(python_regex(p).search(name) for p in manager["managerFilePatterns"])
                for string in manager["matchStrings"]
                for match in python_regex(string).finditer(self.variables(root))
            }
            with self.subTest(root=root):
                self.assertEqual(found, {self.default(root)})

    def test_renovate_offers_only_patch_releases(self) -> None:
        # A new minor needs a Talos release that supports it, so it moves with the
        # Talos upgrade (docs/runbooks/upgrade-talos.md), not on its own.
        disabled = set()
        for rule in config().get("packageRules", []):
            if self.DEP in rule.get("matchPackageNames", []) and rule.get("enabled") is False:
                disabled.update(rule.get("matchUpdateTypes", []))
        self.assertTrue({"major", "minor"} <= disabled, f"disabled update types: {sorted(disabled)}")

    def test_the_patch_release_is_proposed_on_its_own(self) -> None:
        # Renovate proposes only the newest version per major unless minor and
        # patch are separated, so with minors disabled v1.35.x never got a PR.
        separated = any(
            rule.get("separateMinorPatch") is True
            for rule in config().get("packageRules", [])
            if self.DEP in rule.get("matchPackageNames", []) and "matchUpdateTypes" not in rule
        )
        self.assertTrue(separated, "kubernetes/kubernetes needs separateMinorPatch: true")


class GatewayApiTest(unittest.TestCase):
    """Gateway API CRDs are installed by Flux and, at bootstrap, by Talos."""

    DEP = "kubernetes-sigs/gateway-api"
    FILES = (
        "kubernetes/infra/crds/kustomization.yaml",
        "terraform/modules/talos-bootstrap/templates/control_plane.yaml.tftpl",
    )
    PIN = re.compile(r"kubernetes-sigs/gateway-api/(v\d+\.\d+\.\d+)/")

    def pins(self) -> dict[str, set[str]]:
        return {name: set(self.PIN.findall((REPO_ROOT / name).read_text(encoding="utf-8"))) for name in self.FILES}

    def test_flux_and_the_talos_bootstrap_install_the_same_version(self) -> None:
        pins = self.pins()
        for name, versions in pins.items():
            with self.subTest(file=name):
                self.assertEqual(len(versions), 1, f"{name} pins {sorted(versions)}")
        self.assertEqual(len(set().union(*pins.values())), 1, pins)

    def test_renovate_stays_below_the_minor_cilium_does_not_know(self) -> None:
        # Cilium implements the Gateway API it is built against (sigs.k8s.io/gateway-api
        # in its go.mod); CRDs newer than that can carry fields it ignores. Raise the
        # cap together with the Cilium chart.
        caps = [
            rule["allowedVersions"]
            for rule in config().get("packageRules", [])
            if self.DEP in rule.get("matchPackageNames", []) and "allowedVersions" in rule
        ]
        self.assertEqual(len(caps), 1, caps)
        match = re.fullmatch(r"<(\d+)\.(\d+)\.0", caps[0])
        self.assertTrue(match, caps[0])
        pinned = next(iter(set().union(*self.pins().values())))
        major, minor = (int(x) for x in pinned.lstrip("v").split(".")[:2])
        self.assertLess((major, minor), (int(match.group(1)), int(match.group(2))))


class OnePasswordOperatorTest(unittest.TestCase):
    """The connect chart's operator.version is pinned in our values, apart from the chart
    version; without a manager it stayed at 1.12.0 past 1.12.1's CA security fix."""

    VALUES = "kubernetes/infra/controllers/onepassword-operator/values.yaml"
    DEP = "docker.io/1password/onepassword-operator"

    def pinned(self) -> str:
        text = (REPO_ROOT / self.VALUES).read_text(encoding="utf-8")
        match = re.search(r'(?m)^operator:\n(?:  .*\n)*?  version: "([^"]+)"', text)
        assert match, "operator.version not found"
        return match.group(1)

    def test_renovate_reads_the_operator_version(self) -> None:
        text = (REPO_ROOT / self.VALUES).read_text(encoding="utf-8")
        found = {
            match.group("currentValue")
            for manager in config().get("customManagers", [])
            if manager.get("depNameTemplate") == self.DEP
            and any(python_regex(p).search(self.VALUES) for p in manager["managerFilePatterns"])
            for string in manager["matchStrings"]
            for match in python_regex(string).finditer(text)
        }
        self.assertEqual(found, {self.pinned()})


def flux_documents() -> list[tuple[str, str]]:
    documents = []
    for path in sorted((REPO_ROOT / "kubernetes").rglob("*.yaml")):
        for document in path.read_text(encoding="utf-8").split("\n---"):
            documents.append((path.relative_to(REPO_ROOT).as_posix(), document))
    return documents


def metadata_field(document: str, field: str) -> str | None:
    block = re.search(r"(?ms)^metadata:\n((?:  .*\n?)*)", document)
    match = block and re.search(rf"(?m)^  {field}: *\"?([^\"\s]+)", block.group(1))
    return match.group(1) if match else None


class HelmReleaseSourceTest(unittest.TestCase):
    """Renovate's flux manager pairs a HelmRelease with its HelmRepository by the literal
    name and namespace in Git. A repository whose namespace only a kustomization adds is
    invisible to it, so the chart version is never updated (grafana-operator sat at 5.25.0
    while its CRDs were tracked)."""

    SOURCE = re.compile(
        r"(?ms)^      sourceRef:\n        kind: HelmRepository\n        name: (\S+)\n(?:        namespace: (\S+)\n)?"
    )

    def test_every_helm_release_names_a_repository_defined_with_that_namespace(self) -> None:
        documents = flux_documents()
        repositories = {
            (metadata_field(doc, "name"), metadata_field(doc, "namespace"))
            for _, doc in documents
            if re.search(r"(?m)^kind: HelmRepository$", doc)
        }
        for path, doc in documents:
            if not re.search(r"(?m)^kind: HelmRelease$", doc):
                continue
            source = self.SOURCE.search(doc)
            if not source:
                continue
            wanted = (source.group(1), source.group(2) or metadata_field(doc, "namespace"))
            with self.subTest(file=path, release=metadata_field(doc, "name")):
                self.assertIn(wanted, repositories)

    def test_grafana_operator_chart_and_crds_update_together(self) -> None:
        groups = {
            rule.get("groupName")
            for rule in config().get("packageRules", [])
            if {"grafana-operator", "grafana/grafana-operator"} <= set(rule.get("matchPackageNames", []))
        }
        self.assertTrue(groups - {None}, "no group holds both the chart and its CRDs")


class FluxCliTest(unittest.TestCase):
    DEVCONTAINER = REPO_ROOT / ".devcontainer" / "devcontainer.json"

    def pinned(self) -> str | None:
        text = self.DEVCONTAINER.read_text(encoding="utf-8")
        match = re.search(r'"ghcr\.io/petebeegle/devcontainer-features/flux:\d+":\s*\{\s*"version":\s*"([^"]+)"', text)
        return match.group(1) if match else None

    def test_the_devcontainer_flux_cli_matches_every_cluster(self) -> None:
        # An unpinned CLI drifted to a newer Flux; terraform/scripts/flux-install.sh then refuses
        # to bootstrap, and without that guard it would upgrade the cluster and commit to main.
        pinned = self.pinned()
        self.assertRegex(pinned or "", r"^\d+\.\d+\.\d+$")
        for gotk in sorted((REPO_ROOT / "kubernetes" / "clusters").glob("*/flux-system/gotk-components.yaml")):
            with self.subTest(cluster=gotk.parts[-3]):
                version = re.search(r"Flux Version: v(\S+)", gotk.read_text(encoding="utf-8"))
                self.assertEqual(pinned, version.group(1) if version else None)

    def test_renovate_bumps_the_cli_in_the_fluxcd_group(self) -> None:
        managers = [
            m for m in config().get("customManagers", [])
            if any("devcontainer" in pattern for pattern in m["managerFilePatterns"])
            and m.get("depNameTemplate") == "fluxcd/flux2"
        ]
        self.assertEqual(len(managers), 1)
        group = next(rule for rule in config()["packageRules"] if rule.get("groupName") == "fluxcd")
        self.assertIn(".devcontainer/devcontainer.json", group["matchFileNames"])


if __name__ == "__main__":
    unittest.main()


class ConfigMigrationTest(unittest.TestCase):
    """Renovate logs "Config needs migrating" for deprecated options and rewrites them
    in memory; keep both configs on current option names so the run log stays clean."""

    def global_config(self) -> dict:
        text = (REPO_ROOT / "kubernetes" / "apps" / "renovate" / "app.yaml").read_text(encoding="utf-8")
        block = re.search(r"(?ms)^      config: \|\n(.*?)^    \S", text)
        self.assertIsNotNone(block, "no inline Renovate config in the HelmRelease")
        return json.loads(block.group(1))

    def test_global_config_uses_base_branch_patterns(self) -> None:
        global_config = self.global_config()
        self.assertNotIn("baseBranches", global_config)
        self.assertEqual(global_config.get("baseBranchPatterns"), ["main"])

    def test_dependency_dashboard_uses_the_object_form(self) -> None:
        self.assertEqual(config().get("dependencyDashboard"), {"enabled": True})
