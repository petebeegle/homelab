from __future__ import annotations

import re
import unittest

from tools.terraform.tests.test_state_backends import TERRAFORM

# RAM each Proxmox host reports as total (proxmox_proxmox_node_memory_memtotal_bytes), in MiB.
HOST_RAM_MIB = {
    "pve01": 63987,
    "pve02": 63990,
    "pve03": 31982,
    "pve04": 31961,
}

# VMs do not hand memory back: the guest fills what it is given with page cache, so the host
# ends up holding every VM's full allocation. On top of that the host itself and QEMU use about
# 3.7 GiB, and the "Proxmox Host Memory Headroom Low" alert fires under 3 GiB free. Leaving
# 7 GiB unallocated keeps a host above that line once its VMs are fully resident.
RESERVE_MIB = 7 * 1024

# Hosts known to be over budget, each with the reason it is still allowed. Remove an entry when
# the host is fixed; the test fails if an entry is no longer needed.
KNOWN_OVER_BUDGET = {
    "pve03": "VM 162 is allocated 32000 MiB on a 31982 MiB host; not resized yet",
}


def nodes(root: str) -> list[dict[str, str]]:
    """The VMs in a root's `nodes` variable default."""
    text = (TERRAFORM / root / "variables.tf").read_text(encoding="utf-8")
    variable = re.search(r'(?ms)^variable "nodes" \{\n(.*?)^\}', text)
    assert variable, f"terraform/{root}/variables.tf has no nodes variable"
    default = re.search(r"(?ms)^  default = \[\n(.*?)^  \]", variable.group(1))
    assert default, f"terraform/{root}/variables.tf gives nodes no default"
    return [
        dict(re.findall(r'(?m)^\s+(\w+)\s+=\s+"?([^",\s]+)"?,?\s*$', block))
        for block in re.findall(r"(?ms)^    \{\n(.*?)^    \}", default.group(1))
    ]


def allocated_by_host() -> dict[str, int]:
    allocated: dict[str, int] = {}
    for root in ("production", "development"):
        for vm in nodes(root):
            allocated[vm["node"]] = allocated.get(vm["node"], 0) + int(vm["memory"])
    return allocated


class ProxmoxMemoryBudgetTest(unittest.TestCase):
    def test_production_nodes_are_in_git(self) -> None:
        # The VM list and sizes are not secret; they belong in Git, not only in an ignored tfvars.
        self.assertEqual(
            sorted(int(vm["vm_id"]) for vm in nodes("production")),
            [150, 151, 160, 161, 162],
        )

    def test_every_vm_is_on_a_known_host(self) -> None:
        for host in allocated_by_host():
            with self.subTest(host=host):
                self.assertIn(host, HOST_RAM_MIB)

    def test_each_host_keeps_headroom_once_its_vms_are_fully_resident(self) -> None:
        for host, allocated in allocated_by_host().items():
            if host in KNOWN_OVER_BUDGET:
                continue
            with self.subTest(host=host):
                self.assertGreaterEqual(
                    HOST_RAM_MIB[host] - allocated,
                    RESERVE_MIB,
                    f"{host}: {allocated} MiB of VMs on {HOST_RAM_MIB[host]} MiB leaves under "
                    f"{RESERVE_MIB} MiB for the host",
                )

    def test_known_exceptions_are_still_over_budget(self) -> None:
        allocated = allocated_by_host()
        for host in KNOWN_OVER_BUDGET:
            with self.subTest(host=host):
                self.assertLess(HOST_RAM_MIB[host] - allocated.get(host, 0), RESERVE_MIB)
