from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_SOURCE = REPO_ROOT / "terraform" / "scripts" / "flux-install.sh"

# `flux version --client -o yaml` prints $FAKE_FLUX_CLIENT; `flux bootstrap` is logged.
FAKE_FLUX = r"""#!/usr/bin/env bash
echo "flux $*" >> "$FAKE_LOG"
if [ "$1 $2" = "version --client" ]; then printf 'flux: %s\n' "$FAKE_FLUX_CLIENT"; fi
"""

# The source-controller Deployment's version label is $FAKE_CLUSTER_FLUX; unset means no Flux yet.
FAKE_KUBECTL = r"""#!/usr/bin/env bash
echo "kubectl $*" >> "$FAKE_LOG"
if [ -z "${FAKE_CLUSTER_FLUX:-}" ]; then
  echo 'Error from server (NotFound): deployments.apps "source-controller" not found' >&2
  exit 1
fi
printf '%s' "$FAKE_CLUSTER_FLUX"
"""

FAKE_SECRETS = r"""#!/usr/bin/env bash
echo "install-flux-bootstrap-secrets" >> "$FAKE_LOG"
"""


class FluxInstallVersionGuardTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        scripts = self.tmp / "scripts"
        scripts.mkdir()
        shutil.copy(SCRIPT_SOURCE, scripts / "flux-install.sh")
        (scripts / "install-flux-bootstrap-secrets.sh").write_text(FAKE_SECRETS, encoding="utf-8")
        (scripts / "install-flux-bootstrap-secrets.sh").chmod(0o755)
        bin_dir = self.tmp / "bin"
        bin_dir.mkdir()
        for name, body in (("flux", FAKE_FLUX), ("kubectl", FAKE_KUBECTL)):
            (bin_dir / name).write_text(body, encoding="utf-8")
            (bin_dir / name).chmod(0o755)
        self.log = self.tmp / "log"
        self.log.touch()
        self.script = scripts / "flux-install.sh"
        self.env = {
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "FAKE_LOG": str(self.log),
            "FLUX_BOOTSTRAP_PATH": "./kubernetes/clusters/production",
            "GITHUB_USER": "someone",
            "FAKE_FLUX_CLIENT": "v2.9.6",
        }

    def run_script(self, **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["bash", str(self.script)], env={**self.env, **env}, capture_output=True, text=True)

    def calls(self) -> str:
        return self.log.read_text(encoding="utf-8")

    def test_a_cluster_without_flux_is_bootstrapped(self) -> None:
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("install-flux-bootstrap-secrets", self.calls())
        self.assertIn("flux bootstrap github", self.calls())

    def test_a_cluster_on_the_cli_version_is_bootstrapped(self) -> None:
        result = self.run_script(FAKE_CLUSTER_FLUX="v2.9.6")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("flux bootstrap github", self.calls())

    def test_a_different_cli_version_never_touches_the_cluster_or_main(self) -> None:
        # flux bootstrap would install the CLI's Flux and commit gotk-components.yaml to main,
        # skipping the Renovate PR and the development test.
        result = self.run_script(FAKE_CLUSTER_FLUX="v2.9.6", FAKE_FLUX_CLIENT="v2.10.0")
        self.assertEqual(result.returncode, 1)
        self.assertIn("v2.10.0", result.stderr)
        self.assertIn("v2.9.6", result.stderr)
        self.assertNotIn("install-flux-bootstrap-secrets", self.calls())
        self.assertNotIn("flux bootstrap", self.calls())

    def test_the_cluster_is_read_with_the_bootstrap_kubeconfig(self) -> None:
        self.run_script(FAKE_CLUSTER_FLUX="v2.9.6", KUBECONFIG="/kc/prod")
        self.assertIn("-n flux-system get deployment source-controller", self.calls())


if __name__ == "__main__":
    unittest.main()
