from __future__ import annotations

import importlib
import io
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from contextlib import redirect_stdout
from pathlib import Path


TOOLS_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = TOOLS_DIR.parent
SHIM_PATH = TOOLS_DIR / "foundry_bluegreen.py"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import foundry_bluegreen_pkg as foundry_bluegreen


class FakeRunner:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], str | None]] = []

    def run(self, args, *, input_text=None):
        self.calls.append((list(args), input_text))
        command = " ".join(args)
        stdout = ""
        if "get pvc" in command:
            stdout = "pvc-blue pvc-green"
        elif "get volumesnapshot" in command:
            stdout = "snapcontent-1"
        return foundry_bluegreen.CommandResult(args=args, stdout=stdout)


class FoundryBlueGreenTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.write_minimal_repo()

    def write(self, path: str, text: str) -> None:
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def write_minimal_repo(self) -> None:
        self.write("tools/foundry_bluegreen.py", "tool version\n")
        self.write("kubernetes/infra/controllers/nfs-csi/app.yaml", "nfs\n")
        self.write("kubernetes/apps/foundry-bluegreen-fixture/kustomization.yaml", "fixture\n")
        self.write(
            "kubernetes/apps/foundryvtt/deployment.yaml",
            """---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: foundryvtt
spec:
  replicas: 1
""",
        )
        self.write(
            "kubernetes/apps/foundryvtt/service.yaml",
            """---
apiVersion: v1
kind: Service
metadata:
  name: foundryvtt
spec:
  selector:
    app: foundryvtt
    foundryvtt.petebeegle.com/color: blue
""",
        )
        self.write(
            "kubernetes/apps/foundryvtt/kustomization.yaml",
            """---
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
resources:
  - deployment.yaml
  - service.yaml
  - pvc.yaml
""",
        )
        self.write("kubernetes/apps/foundryvtt/pvc.yaml", "blue pvc\n")

    def args(self, command: str, **kwargs) -> Namespace:
        values = {
            "root": self.root,
            "evidence": Path(".codex/tmp/foundry-bluegreen-dev-rehearse.json"),
            "command": command,
        }
        values.update(kwargs)
        return Namespace(**values)

    def test_importable_package_exposes_legacy_helpers(self) -> None:
        package = importlib.import_module("foundry_bluegreen_pkg")

        self.assertIs(package.CommandResult, foundry_bluegreen.CommandResult)
        self.assertIs(package.FoundryBlueGreenError, foundry_bluegreen.FoundryBlueGreenError)
        self.assertTrue(callable(package.build_parser))
        self.assertTrue(callable(package.command_prepare))

    def test_cli_shim_remains_executable(self) -> None:
        result = subprocess.run(
            [sys.executable, str(SHIM_PATH), "--help"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Safe, dev-gated blue/green workflow", result.stdout)

    def test_status_accepts_root_after_subcommand(self) -> None:
        parsed = foundry_bluegreen.build_parser().parse_args(["status", "--root", str(self.root)])

        self.assertEqual("status", parsed.command)
        self.assertEqual(self.root, parsed.root)

    def write_current_evidence(self) -> None:
        foundry_bluegreen.write_json(
            self.root / ".codex/tmp/foundry-bluegreen-dev-rehearse.json",
            {
                "status": "succeeded",
                "config_version": foundry_bluegreen.config_version(self.root),
                "completed_at": "2026-05-16T00:00:00Z",
            },
        )

    def quiet(self, func, *args):
        with redirect_stdout(io.StringIO()):
            return func(*args)

    def test_prepare_requires_current_dev_rehearsal(self) -> None:
        with self.assertRaisesRegex(foundry_bluegreen.FoundryBlueGreenError, "dev-rehearse"):
            foundry_bluegreen.command_prepare(
                self.args("prepare", image="felddy/foundryvtt:14.361")
            )

    def test_prepare_pauses_blue_and_adds_green_desired_state(self) -> None:
        self.write_current_evidence()

        self.quiet(
            foundry_bluegreen.command_prepare,
            self.args("prepare", image="felddy/foundryvtt:14.362")
        )

        deployment = (self.root / "kubernetes/apps/foundryvtt/deployment.yaml").read_text()
        service = (self.root / "kubernetes/apps/foundryvtt/service.yaml").read_text()
        kustomization = (self.root / "kubernetes/apps/foundryvtt/kustomization.yaml").read_text()
        green = (self.root / "kubernetes/apps/foundryvtt/deployment-green.yaml").read_text()
        route = (self.root / "kubernetes/apps/foundryvtt/httproute-green-preview.yaml").read_text()
        self.assertIn("replicas: 0", deployment)
        self.assertIn("foundryvtt.petebeegle.com/color: blue", service)
        self.assertIn("felddy/foundryvtt:14.362", green)
        self.assertIn("name: internal", route)
        self.assertIn("foundry-green.${cluster_domain}", route)
        self.assertIn("- snapshot-blue.yaml", kustomization)
        self.assertIn("- deployment-green.yaml", kustomization)

    def test_promote_moves_stable_service_to_green_and_keeps_blue_zero(self) -> None:
        self.write_current_evidence()
        self.quiet(
            foundry_bluegreen.command_prepare,
            self.args("prepare", image="felddy/foundryvtt:14.362")
        )

        self.quiet(foundry_bluegreen.command_promote, self.args("promote"))

        deployment = (self.root / "kubernetes/apps/foundryvtt/deployment.yaml").read_text()
        service = (self.root / "kubernetes/apps/foundryvtt/service.yaml").read_text()
        self.assertIn("replicas: 0", deployment)
        self.assertIn("foundryvtt.petebeegle.com/color: green", service)

    def test_rollback_restores_blue_and_scales_green_down(self) -> None:
        self.write_current_evidence()
        self.quiet(
            foundry_bluegreen.command_prepare,
            self.args("prepare", image="felddy/foundryvtt:14.362")
        )
        self.quiet(foundry_bluegreen.command_promote, self.args("promote"))

        self.quiet(foundry_bluegreen.command_rollback, self.args("rollback"))

        deployment = (self.root / "kubernetes/apps/foundryvtt/deployment.yaml").read_text()
        green = (self.root / "kubernetes/apps/foundryvtt/deployment-green.yaml").read_text()
        service = (self.root / "kubernetes/apps/foundryvtt/service.yaml").read_text()
        self.assertIn("replicas: 1", deployment)
        self.assertIn("replicas: 0", green)
        self.assertIn("foundryvtt.petebeegle.com/color: blue", service)

    def test_dev_rehearse_uses_fixture_and_writes_current_evidence(self) -> None:
        runner = FakeRunner()

        self.quiet(
            foundry_bluegreen.command_dev_rehearse,
            self.args("dev-rehearse", kubeconfig=str(foundry_bluegreen.DEV_KUBECONFIG)),
            runner,
        )

        commands = [" ".join(call[0]) for call in runner.calls]
        self.assertIn("kubectl kustomize " + str(self.root / foundry_bluegreen.FIXTURE_DIR), commands)
        self.assertTrue(any("apply -k" in command for command in commands))
        self.assertTrue(any("deployment/foundry-fixture-blue --replicas=0" in command for command in commands))
        self.assertTrue(any("volumesnapshot/foundry-fixture-blue-rehearsal" in command for command in commands))
        evidence = foundry_bluegreen.read_evidence(
            self.root, Path(".codex/tmp/foundry-bluegreen-dev-rehearse.json")
        )
        self.assertIsNotNone(evidence)
        self.assertEqual(evidence["status"], "succeeded")
        self.assertEqual(evidence["config_version"], foundry_bluegreen.config_version(self.root))

    def test_dev_rehearse_removes_the_fixture_when_it_finishes(self) -> None:
        # The fixture is applied on demand, not kept running by Flux, so a rehearsal cleans up.
        runner = FakeRunner()

        self.quiet(
            foundry_bluegreen.command_dev_rehearse,
            self.args("dev-rehearse", kubeconfig=str(foundry_bluegreen.DEV_KUBECONFIG)),
            runner,
        )

        commands = [" ".join(call[0]) for call in runner.calls]
        namespace_delete = next(i for i, c in enumerate(commands) if "delete namespace/foundry-bluegreen-fixture" in c)
        self.assertIn("--wait", commands[namespace_delete])
        self.assertIn(str(foundry_bluegreen.DEV_KUBECONFIG), commands[namespace_delete])
        # The storage classes use reclaimPolicy Retain, so the volumes and the snapshot content
        # outlive the namespace unless they are deleted by name. Names are read before it goes.
        lookups = [i for i, c in enumerate(commands) if "get pvc" in c or "get volumesnapshot" in c]
        self.assertEqual(len(lookups), 2)
        self.assertLess(max(lookups), namespace_delete)
        after = commands[namespace_delete + 1 :]
        self.assertTrue(any("delete pv pvc-blue pvc-green" in c for c in after), after)
        self.assertTrue(any("delete volumesnapshotcontent snapcontent-1" in c for c in after), after)

    def test_no_standing_fixture_deployment_in_development(self) -> None:
        repo = Path(__file__).resolve().parents[2]
        apps = repo / "kubernetes/clusters/development/apps"
        self.assertFalse((apps / "foundry-bluegreen-fixture.yaml").exists())
        self.assertNotIn("foundry-bluegreen-fixture", (apps / "kustomization.yaml").read_text())
        self.assertFalse(any("clusters/development" in glob for glob in foundry_bluegreen.CONFIG_VERSION_GLOBS))
        self.assertTrue((repo / foundry_bluegreen.FIXTURE_DIR / "kustomization.yaml").exists())

    def test_dev_rehearse_rejects_non_development_kubeconfig_before_kubectl(self) -> None:
        runner = FakeRunner()

        with self.assertRaisesRegex(foundry_bluegreen.FoundryBlueGreenError, "development kubeconfig"):
            foundry_bluegreen.command_dev_rehearse(
                self.args("dev-rehearse", kubeconfig="~/.kube/homelab-production.config"),
                runner,
            )

        self.assertEqual([], runner.calls)
        self.assertIsNone(
            foundry_bluegreen.read_evidence(
                self.root, Path(".codex/tmp/foundry-bluegreen-dev-rehearse.json")
            )
        )

    def test_production_blue_deployment_keeps_immutable_selector_app_only(self) -> None:
        deployment = (
            REPO_ROOT / "kubernetes/apps/foundryvtt/deployment.yaml"
        ).read_text(encoding="utf-8")

        selector = deployment.split("  selector:\n", 1)[1].split("  template:\n", 1)[0]
        template_labels = deployment.split("    metadata:\n", 1)[1].split("    spec:\n", 1)[0]

        self.assertIn("      app: foundryvtt", selector)
        self.assertNotIn("foundryvtt.petebeegle.com/color", selector)
        self.assertIn("        app: foundryvtt", template_labels)
        self.assertIn("        foundryvtt.petebeegle.com/color: blue", template_labels)

    def test_blue_and_green_pods_keep_the_licensed_hostname(self) -> None:
        # Foundry signs its license for the machine's hostname. A pod's default hostname
        # is its name, which changes on every rollout, so each restart would land on the
        # /license page. Both colors pin the same hostname.
        blue = (REPO_ROOT / "kubernetes/apps/foundryvtt/deployment.yaml").read_text(encoding="utf-8")
        green = foundry_bluegreen.green_deployment("felddy/foundryvtt:14.368")
        for name, text in (("blue", blue), ("green", green)):
            with self.subTest(color=name):
                pod_spec = text.split("    spec:\n", 1)[1]
                self.assertRegex(pod_spec, r"(?m)^      hostname: foundryvtt$")


if __name__ == "__main__":
    unittest.main()
