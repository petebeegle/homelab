# Upgrade Talos

Use this runbook to upgrade Talos OS or the Kubernetes version managed by Talos.

## Safety Requirements

- Back up etcd before changing Talos or Kubernetes versions.
- Upgrade one node at a time.
- Upgrade control plane nodes before workers.
- Verify health after each node.
- Use direct node IPs, especially direct control plane IPs for cluster checks.

## Back Up Etcd

```bash
talosctl -n <CP_NODE> etcd snapshot /tmp/etcd-$(date +%Y%m%d).snapshot
```

Do not proceed if the snapshot fails.

## Talos OS Upgrade

Pre-checks:

- Check current version with `talosctl version`.
- Review Talos release notes for breaking changes.
- Confirm the target Talos version supports the current Kubernetes version.
- Confirm cluster health.
- For GPU workers on Proxmox, use the Terraform/Image Factory `nocloud-installer` image instead of the generic `installer` image so Talos keeps Proxmox NoCloud networking while adding extensions such as `siderolabs/i915`.

```bash
talosctl health --nodes <CP_NODE>
```

Upgrade each node:

```bash
talosctl upgrade --nodes <NODE_IP> --image <IMAGE_FACTORY_NOCLOUD_INSTALLER_IMAGE>
```

Verify after each node:

```bash
talosctl health --nodes <CP_NODE>
kubectl get nodes
```

## Kubernetes Upgrade

Kubernetes moves with `kubernetes_version` in
`terraform/{development,production}/variables.tf`. Renovate opens patch-release
PRs for it; minor releases wait for a Talos release that supports them. Do not
run `talosctl upgrade-k8s` without `--dry-run`: it would re-apply Talos's
bootstrap Cilium over the one Flux runs
([decisions](../decisions.md#talos-and-proxmox-are-managed-through-their-own-tools)).

Pre-checks:

- Back up etcd (above).
- Review Kubernetes release notes for removed or deprecated APIs.
- Confirm Flux and core controllers are healthy before starting.
- Confirm Talos supports the target. The dry run is read-only: check that it
  says the Talos version "is compatible", and ignore its manifest diff.

```bash
talosctl upgrade-k8s --to <X.Y.Z> --dry-run
```

Merge the PR, then apply development. Its plan should be one in-place update to
`control_plane_apply` that changes only the kubelet and control-plane images.

Then apply production one node at a time, control planes first. Before moving
to the next node, wait for the node to report the new version and for
`talosctl health` to pass:

```bash
cd terraform/production
terraform apply -target='module.talos_bootstrap.talos_machine_configuration_apply.control_plane_apply["192.168.30.150"]'
terraform apply -target='module.talos_bootstrap.talos_machine_configuration_apply.control_plane_apply["192.168.30.151"]'
terraform apply -target='module.talos_bootstrap.talos_machine_configuration_apply.worker_apply["192.168.30.160"]'
# then 192.168.30.161 and 192.168.30.162; a full plan should then show no changes
```

## Post-Upgrade Verification

```bash
kubectl get nodes
kubectl get kustomization -A
kubectl get helmrelease -A
talosctl -n <NODE_IP> logs kubelet
```

Expected outcomes:

- All nodes are Ready and show expected versions.
- Flux Kustomizations continue reconciling.
- HelmReleases do not show new failures.
- Kubelet logs do not show persistent errors.
