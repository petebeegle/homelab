# Troubleshooting

Symptom-to-fix tables for the four areas that fail most often. For a Flux
object that is not Ready, start with
[diagnose-kustomization](./runbooks/diagnose-kustomization.md) or
[diagnose-helmrelease](./runbooks/diagnose-helmrelease.md). Why things are set
up this way is in [decisions.md](./decisions.md).

## Storage (Synology NFS CSI)

The Synology CSI runs in namespace `dataplane` and must be healthy before any
PVC workload can schedule. The storage class is always `nfs-csi-storage`
(`nfs-csi-media-storage` for media). The NAS is `192.168.30.99`.

```bash
kubectl get storageclass
kubectl describe pvc <name> -n <namespace>
kubectl logs -n dataplane -l app=synology-csi-node
```

| Symptom | Cause | Fix |
|---------|-------|-----|
| "Couldn't find any host available" | Subfolder bug in older CSI versions | Keep volumes at the share root, not in subfolders |
| PVC stuck `Pending` | NFS export permissions wrong | Add the worker node CIDR to the NFS export allow-list |
| Mount failures | NFS v4.1 unreachable | Check `192.168.30.99` is reachable from the node subnet |
| UID/GID mismatch | Container user differs from NFS permissions | Set `securityContext.fsGroup` to match the export |
| ext4 quota errors | Wrong volume type | Recreate the volume as Btrfs on DSM |

NFS exports must allow the homelab VLAN `192.168.30.0/24`, and the devcontainer
subnet `172.17.0.0/16` when developing locally. Use Btrfs volumes (quota and
shared-folder support) and NFS v4.1 for volumes shared by several pods. To
grow a volume, see [resize-pvc](./runbooks/resize-pvc.md).

## Networking (Cilium and Gateway API)

Use the Kubernetes MCP for resource inspection and fall back to the CLI only for
Cilium connectivity tests it cannot produce.

| Symptom | Check |
|---------|-------|
| Gateway has no IP | `l2announcements.enabled: true` in the Cilium HelmRelease values, and the L2 announcement and IP pool resources |
| TLS fails on a Gateway-terminated route | cert-manager Certificates are Ready (`kubectl get cert -A`) and the wildcard Secret exists |
| Passthrough route fails | `TLSRoute` is attached to the right gateway, DNS points at that gateway's address, and the backend completes a TLS handshake for the SNI |
| Source IP not preserved | Cilium handles this itself; do not set `externalTrafficPolicy` |
| Route does not work | `kubectl get httproute <name> -o yaml` (or `tlsroute`) shows `Accepted` and `Programmed` |

`kubeProxyReplacement` must be `true` for Gateway API to work. Changing the CNI
after deployment is very disruptive; avoid it unless necessary.

To expose an internal service: confirm the Service and port, then add an
`httproute.yaml` attached to Gateway `internal` in namespace `gateway`, section
`https-gateway`, with a host of `<app>.lab.petebeegle.com`. For a host outside
the cluster (Proxmox, UniFi, the NAS) use an `ExternalName` Service, or manual
`Endpoints` plus a Service, and a `TLSRoute` in `passthrough` mode. The
existing examples are in `kubernetes/apps/external/`.

## Observability (Grafana, Loki, Mimir, Alloy)

Alloy collects metrics and logs, Mimir stores metrics, Loki stores logs, and
Grafana shows dashboards and runs alert rules.

| Symptom | Check |
|---------|-------|
| Mimir out of memory | Raise the memory limits in the HelmRelease values; reduce the initial metric burst on restart |
| Loki ingestion errors | Storage backend (MinIO) connectivity and bucket permissions |
| Loki queries fail with `too many unhealthy instances in the ring` while the ring metrics show every ingester `ACTIVE` | The memberlist cluster has split: compare `loki_memberlist_client_cluster_members_count` across the read, write and backend Services, and check whether `cortex_ring_oldest_member_timestamp{name="ingester"}` has stopped advancing on read. `rejoin_interval` in the Loki values heals a split within a minute; if it has not, restart the pod on the smaller side |
| No metrics in Grafana | Alloy is scraping the target (the Service or pod needs `prometheus.io/scrape: "true"`) and the discovery config in `kubernetes/infra/monitoring/alloy/config/config.alloy` is right |
| One Alloy pod not Ready, its CPU at the limit, and a node's logs missing from Loki | Compare the pod's memory with GOMEMLIMIT (90% of its limit, logged as `GOMEMLIMIT is updated`). Near it, Go garbage-collects without pause. Restart the pod (`kubectl -n alloy delete pod <pod>`), then raise the memory limit in `kubernetes/infra/monitoring/alloy/app.yaml` if it climbs back |
| Alloy not forwarding | The Mimir and Loki endpoint URLs and auth in `config.alloy` |
| An alert on a `kube_*` metric never fires, or reads 0 with no series behind it | kube-state-metrics series carry `namespace="monitoring"` (where it runs); the object's namespace is `exported_namespace`. Select on `exported_namespace`, and evaluate the expression without `OR vector(0)` to see that it matches series (`tools/tests/test_alert_rules_kube_state_namespace.py`) |
| Alert fired but no Discord message | Grafana alert state, then the `pretty-discord-alerts` relay: [discord-alert-delivery-health](./runbooks/discord-alert-delivery-health.md) |

## Talos

Talos nodes have no SSH. Use `talosctl` against direct control-plane IPs, never
the Kubernetes API VIP; worker nodes cannot forward Talos API requests. The
kube-apiserver needs a healthy etcd, so check etcd first, then kubelet, then the
controller runtime, then workloads.

```bash
talosctl health --nodes <CP_NODE>
talosctl -n <NODE_IP> etcd members
talosctl -n <NODE_IP> etcd status
talosctl -n <NODE_IP> image ls --namespace system
```

| Symptom | Cause and fix |
|---------|---------------|
| Certificate IP errors | A subnet conflict with the pod CIDR `10.244.0.0/16` or service CIDR `10.96.0.0/12` |
| Talos API unreachable on a worker | Workers cannot forward; target a control-plane IP directly |
| etcd membership looks wrong | Compare the expected control-plane count with `etcd members` |
| A VM `terraform apply` or reboot hangs; `talosctl get machinestatus` says `shutting down` and `dmesg` stops at `cordonAndDrainNode` | Talos drains the node before it powers off, and a pod whose PodDisruptionBudget allows 0 evictions blocks that drain. On the iGPU workers that is the single-instance `immich-postgres` (`immich-postgres-primary`). Delete the pod (`kubectl -n immich delete pod immich-postgres-1`). Its PVC is `local-path`, as is Jellyfin's `/config`, so neither pod can run anywhere else: it stays Pending until its own node is back. Uncordon as soon as the node is Ready. |

Upgrades: [upgrade-talos](./runbooks/upgrade-talos.md).

## Flux and Helm

| Symptom | Cause and fix |
|---------|---------------|
| Upgrade fails with `server-side apply failed ... webhooks[n].sideEffects: Required value`, then rolls back | The new chart drops a webhook entry whose CA bundle cert-manager's cainjector injects. Cainjector still owns part of the entry, so server-side apply leaves a stub. Set `spec.upgrade.serverSideApply: disabled` on the HelmRelease (see the intel operator) |
| `helm template`, Flux render or a HelmRelease fails with `values don't meet the specifications of the schema(s)` and `external schema $ref resolution is not supported: https://...` | Since v4.3.3, Helm refuses a chart schema `$ref` that points outside the chart. Bump to a chart release with an inlined schema if there is one. If not, set `disableSchemaValidation: true` under both `install` and `upgrade` for that release only, and list it in `tools/tests/test_helm_schema_validation.py`; see [decisions](./decisions.md#helm-validates-every-charts-values-schema-except-immichs) |
| A cluster apply stops at `terraform_data.bootstrap_script` with `flux CLI is vX but the cluster runs Flux vY` | `terraform/scripts/flux-install.sh` refuses to run `flux bootstrap` with a CLI that differs from the cluster's Flux. Bootstrap would install the CLI's Flux and commit `gotk-components.yaml` straight to `main`. Install the flux CLI version the cluster runs (`kubectl -n flux-system get deploy source-controller -o jsonpath='{.metadata.labels.app\.kubernetes\.io/version}'`) and re-run; upgrade Flux itself through the Renovate `fluxcd` PR |

## Apps

| Symptom | Cause and fix |
|---------|---------------|
| WireGuard connects and `*.lab` names resolve, but pages stay blank, mostly on mobile data | The client's tunnel MTU is too large for the path, so large packets are dropped. Set `MTU = 1280` on the client or regenerate it; see [WireGuard](./runbooks/wireguard.md#mtu). A blank page from a LAN-only app is expected: the VPN reaches only what is attached to `gateway/external` |
| Foundry redirects every visitor to `/license` after a restart, and logs `Software license verification failed` | Foundry signs `/data/Config/license.json` for the hostname it runs on. The Deployment pins `hostname: foundryvtt` so a rollout keeps it; if the pod ever ran under another hostname, the license must be signed again. Open `/license`, accept the license agreement and submit; Foundry signs it for the current hostname. If the key field is empty, rename `/data/Config/license.json` to `license.json.bak` in the pod and restart it first: the image then fills in the key from `FOUNDRY_LICENSE_KEY` (log: `Applying license key passed via FOUNDRY_LICENSE_KEY`), but the agreement still has to be accepted on `/license` |
