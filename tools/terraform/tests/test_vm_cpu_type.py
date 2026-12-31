"""Talos VMs see their Proxmox host's real CPU.

`x86-64-v2-AES` hides AVX, AVX2, BMI2 and FMA from the guests. On it, Chromium
in a 1-CPU pod took 12.4-13.1 s to render Jellyfin's sign-in page that a native
CPU renders in 1.7 s (#659). `host` passes the real CPU through. Its one cost,
live migration only between identical CPUs, does not apply: every VM is pinned
to one host by `node_name`, the iGPU workers have PCI passthrough, and no VM is
an HA resource. Revisit (`x86-64-v3` is the portable choice) before adding HA or
live migration.
"""
from __future__ import annotations

import re
import unittest

from tools.terraform.tests.test_state_backends import TERRAFORM

MODULE = TERRAFORM / "modules/vm/main.tf"


def cpu_block() -> str:
    match = re.search(r"(?ms)^  cpu \{\n(.*?)^  \}", MODULE.read_text(encoding="utf-8"))
    assert match, "the VM module has no cpu block"
    return match.group(1)


class VmCpuTypeTest(unittest.TestCase):
    def test_vms_use_the_host_cpu(self) -> None:
        self.assertRegex(cpu_block(), r'(?m)^\s+type\s+=\s+"host"$')

    def test_no_vm_is_live_migrated_by_proxmox_ha(self) -> None:
        # `host` is safe only while no VM can be moved live between hosts.
        for path in sorted(TERRAFORM.rglob("*.tf")):
            if ".terraform" in path.parts:
                continue
            with self.subTest(file=str(path.relative_to(TERRAFORM))):
                self.assertNotIn("proxmox_virtual_environment_haresource", path.read_text(encoding="utf-8"))

    def test_both_clusters_build_their_nodes_from_this_module(self) -> None:
        for root in ("development", "production"):
            with self.subTest(root=root):
                self.assertIn('source = "../modules/vm"', (TERRAFORM / root / "main.tf").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
