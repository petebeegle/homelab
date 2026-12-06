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

Pre-checks:

- Confirm the target Kubernetes version is supported by the current Talos version.
- Review Kubernetes release notes for removed or deprecated APIs.
- Confirm Flux and core controllers are healthy before starting.
- Run a dry run first.

```bash
talosctl upgrade-k8s --to <X.Y.Z> --dry-run
```

Apply only after the dry run is clean:

```bash
talosctl upgrade-k8s --to <X.Y.Z>
```

Renovate opens patch-release PRs for `kubernetes_version` in
`terraform/{development,production}/variables.tf`. Minor releases wait for a
Talos release that supports them. Upgrade development, then production, with
`upgrade-k8s` as above. Only then merge the PR and run `terraform apply`, which
writes the images the nodes already run. Applying first would roll the new
images without the checks and node-by-node order that `upgrade-k8s` gives.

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
