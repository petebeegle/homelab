# Decisions

The choices that shape this repo and are not obvious from reading it. Each
entry says what was chosen, why, and what it rules out. If a decision changes,
edit its entry; git history keeps the old wording.

Earlier versions of this page were sixteen separate records numbered ADR-0001
to ADR-0016. They are in git history up to commit `850c034`.

## Changes go through pull requests, and the check is the evidence

- Nothing is committed to `main`. One change, one branch, one pull request. Git
  is the source of truth; Flux applies what is on `main`.
- Manual cluster edits are temporary break-glass actions and get backfilled into
  Git if they should stay.
- Required checks gate the merge (`Pre-commit`, `Verification / harness`).
  `dev-smoke` deploys a PR's change to the development cluster and tests it. It
  is informational today and becomes required once it has run stably (issue
  #477).
- Anything `dev-smoke` does not cover (Terraform, Flux wiring, infrastructure,
  Gateway routes, storage, secret references, apps without a smoke profile) is
  validated in the development cluster by hand, and the PR description says what
  was run and what it showed.
- Automatic merging is limited to Renovate, non-major updates, and files that
  development deploys, so `dev-smoke` tests them: the smoke-tested apps and the
  infrastructure development runs. Production-only infrastructure, Terraform,
  workflows and Flux itself never auto-merge. It starts before `dev-smoke` is
  required because Renovate merges itself only once every check on the PR is
  green, `dev-smoke` included (`platformAutomerge: false`; GitHub auto-merge
  would wait for the required checks only). A Renovate PR inside those paths
  that `dev-smoke` could not test (two apps at once, say) fails rather than
  passing as "not smoke-tested". The details are in
  [the Renovate runbook](runbooks/renovate.md#auto-merge).
- Tests come first where the change has testable behaviour. Review enforces it.
- Two local guards stay on for agents: no unencrypted secret manifests, and no
  `terraform apply` without a plan.
- The development cluster's only alert is `dev-heartbeat`, and it does not rely
  on GitHub's cron. GitHub fires scheduled workflows on this repo only every few
  hours (a 10h40m gap between `*/30` runs was seen in November 2026), so the
  heartbeat counts a success of any job on the `homelab-dev` runner (`dev-cleanup`
  or `dev-smoke`'s `smoke` job) and allows 12 hours, longer than any gap seen.
  For the same reason every smoke run also sweeps stale `pr-*` environments
  rather than leaving that to `dev-cleanup` alone.
- The CI runner (`homelab-dev`) runs in **production**, not in the development
  cluster it tests. A test harness inside the system under test dies with it:
  a PR that breaks development's networking would kill the runner before it
  could restore development or report the failure (#522). In production it
  holds no production credentials (no ServiceAccount token, no RBAC), reaches
  development only as the narrow `dev-runner` account through a kubeconfig in
  the "cluster production" vault, and a default-deny `CiliumNetworkPolicy`
  lets it reach only DNS, GitHub, npm, and development's API server and
  internal gateway. Requests to production's gateways get Cilium's `403 Access
  denied`. The cost is that CI depends on production being up.

**Why.** A per-change paper trail (spec, plan, tasks, evidence files) grew to
about 9,000 lines of tooling and 325 committed files, and the evidence was
hand-written. A check that deploys the change and tests it is stronger evidence
than a file saying someone did.

**Rules out.** Per-PR process artifacts, hooks that require them, and hard
smoke gates for apps that have no smoke profile.

Procedure: [runbooks/change-workflow.md](./runbooks/change-workflow.md).

## Ingress is Gateway API, never `Ingress`

- Routes are `HTTPRoute` or `TLSRoute`. There are five gateways in namespace
  `gateway`: `internal` (LAN), `external` (WireGuard service plane, not the
  internet), `public` (reached through Cloudflare Tunnel, needs a cloudflared
  ingress rule too), and `passthrough` and `external-passthrough` for TLS that
  ends at the target (LAN and WireGuard respectively).
- Use `HTTPRoute` when the cluster should present the trusted certificate or hide
  a backend port. Use `TLSRoute` passthrough only when the target terminates TLS
  itself with a certificate that is valid for the hostname.
- Hostnames use `${cluster_domain}` in shared manifests.

**Why.** Cilium already provides Gateway API, L2 address announcement and
kube-proxy replacement in one layer, and Gateway API separates shared listeners
from app-owned routes. `kubeProxyReplacement: true` and L2 announcements are
ingress-critical settings.

**Synology DSM is the exception that explains the rule.** DSM's own certificate
is not trusted for `synology.petebeegle.com`, Cilium does not originate HTTPS
upstream because a Service says `appProtocol: https`, and DSM's HTTP port
redirects browsers to `:5001`. So the gateway terminates HTTPS with a
cert-manager certificate and sends HTTP to an in-cluster nginx proxy
(`synology-proxy`), which talks HTTPS to the NAS on 5001 and rewrites redirects
that would expose the backend port. DNS for that name points at the internal
gateway, not the NAS.

## The dev box runs in production and holds development credentials only

- Claude's always-on devcontainer is a pod in production (`kubernetes/apps/devbox`),
  not in development, which it tests and which a bad PR can take down, and not on
  the NAS, which has neither the memory nor the spare capacity.
- It is fenced like the CI runner: no ServiceAccount token, no RBAC, the
  `dev-runner` kubeconfig only, and an egress allow-list. It is reachable from the
  Claude app, so it never gets production, Talos or Terraform credentials.
- It is not break glass. A production outage can take it down, so production
  repairs stay on a computer outside the cluster.
- Its own Flux Kustomization and a digest-pinned image keep unrelated merges from
  restarting it mid-session.
- Tetragon watches it in log-only mode and Grafana alerts on what it sees. Blocking
  waits until the policy has run quietly long enough to trust it not to stop real work.

## Storage is NFS on the Synology, except Jellyfin's config

- `nfs-csi-storage` (default, `/volume2/Homelab`) is for app data.
  `nfs-csi-media-storage` (`/volume1/Media`) is opt-in for media and downloads.
  Both use `reclaimPolicy: Retain`: deleting a claim leaves the data on the NAS.
  The exception is development's branch environments: their cleanup switches the
  Released volumes of a removed `<app>-<slug>` namespace to `Delete`, so smoke runs
  do not leave a copy of the app's data on the NAS each time.
- Use Btrfs volumes on the NAS (the CSI driver's quota support needs them), and
  NFS v4.1 for volumes shared by several pods.
- NFS-backed apps depend on the `nfs-csi` Kustomization. Nothing PVC-backed
  schedules while the CSI driver is unhealthy.

**Exception: Jellyfin's `/config` is on `local-path`.** Jellyfin does
latency-sensitive SQLite and plugin I/O under `/config`, which competed with
media reads and Sonarr/Radarr imports on the NAS. Media stays on NFS. The cost:
the config volume is tied to one iGPU worker node, Jellyfin cannot move if that
node is lost, and nothing in this repo backs the volume up. The old NFS copy
used for the migration was removed in November 2026.

## Secrets live in 1Password, not in Git

- Every Secret a workload reads comes from 1Password: an ID-only
  `OnePasswordItem` in the repo, and the operator writes `<name>-onepassword` in
  the cluster. Production reads vault `cluster production` every two hours; development
  reads its own vault and holds none of production's values.
- **Why:** SOPS meant every secret change was made twice during the move, and
  one Age key could read every production secret. 1Password was already the
  bootstrap's trust root. Moved in #490 (#576 to #583, 2026-11-29 to 12-01).
- No committed Kubernetes Secret may carry values, encrypted or not.
  `tools/policy/check_secret_manifests.py` enforces it in pre-commit, CI and the
  agents' secret guard. The one allowed shape is an empty
  `kubernetes.io/service-account-token` Secret.
- No cluster decrypts SOPS or holds an age key, and the bootstrap installs
  only the 1Password operator token (`tools/tests/test_no_cluster_decrypts_sops.py`).
  Older commits stay encrypted to the retired key, kept as "SOPS age key" in
  `cluster bootstrap` only to read history.
- Terraform's own sensitive inputs live in ignored local `*.tfvars` files, kept
  as 1Password documents. They are operator inputs, not cluster state.

## Talos and Proxmox are managed through their own tools

- Talos nodes have no SSH. Everything goes through `talosctl`, aimed at direct
  control-plane IPs, never the Kubernetes API VIP (workers cannot forward Talos
  API calls). Diagnose in order: etcd, kubelet, controller runtime, workloads.
- The Proxmox hosts are Proxmox VE 9 on Debian Trixie. They use the
  no-subscription repository because they have no enterprise subscription. That
  is a homelab choice, not a general production recommendation.
- VM memory is sized so each host keeps at least 7 GiB unallocated. A VM never
  gives memory back: the guest fills what it is given with page cache, so the
  host ends up holding every VM's full allocation, plus about 3.7 GiB for itself
  and QEMU. With 47000 MiB workers, pve01 and pve02 sat at 2.5 and 3.1 GiB free
  from August 2026 and pve01 swapped. The workers are 36000 MiB because they
  needed at most 23 GiB (July 2026), about 13 GiB since, and about 22 GiB if one
  worker has to carry the other's pods. The pve03 worker (VM 162) is 24000 MiB:
  its guest peaked at 5.6 GiB over the 90 days to December 2026, and at 32000
  MiB it was allocated more than the 31982 MiB host has.
  `tools/terraform/tests/test_proxmox_memory_budget.py` holds every host to the
  reserve.
- Kubernetes is upgraded by changing `kubernetes_version` in Terraform and
  applying it, not with `talosctl upgrade-k8s`. That command also re-applies
  Talos's bootstrap manifests, and those include a Cilium rendered at bootstrap
  (`terraform/modules/talos-bootstrap/network.tf`) that is not the Cilium Flux
  runs. In December 2026 its dry run would have turned Hubble off, changed the
  `cilium` DaemonSet's pod template, and stripped the Helm and Flux ownership
  metadata from every Cilium object and the `flux-system` namespace. Changing
  the machine config updates only the kubelet and control-plane images.

## Terraform state lives in S3 on the NAS

- Every Terraform root keeps its state in the bucket `terraform-state` at
  `https://s3.petebeegle.com`, one key per root, with the S3 backend's
  `use_lockfile` for locking (#486). The NAS outlives both clusters, so state is
  there when a cluster has to be rebuilt. Loki and Mimir's MinIO and
  CloudNativePG run inside production and are ruled out for the same reason.
- The server is Versity S3 Gateway (`versitygw`), the Container Manager project
  `s3`, applied by hand from `scripts/synology/s3/docker-compose.yaml` like
  Nexus. `terraform/external/synology/s3.tf` owns its folders, keys and `.env`.
  The Synology provider's `synology_container_project` (0.6.11) is not used: it
  starts a project and then fails to decode the build log, dropping it from
  state, and it cannot record an update. Its POSIX backend stores
  objects, and old versions, as plain files under `/volume2/docker/s3`. MinIO
  was the first choice, but its open-source project is archived and its images
  were withdrawn in 2025. Garage has no object versioning.
- The hostname is `s3.petebeegle.com`, not under `lab.petebeegle.com`. LAN DNS
  answers every `*.lab` name with the production gateway, so state behind such a
  name would vanish with production. NAS services use public Cloudflare
  DNS-only records pointing at the NAS's private address (`192.168.30.99`),
  served by the Synology reverse proxy with their own certificates, like
  `docker-registry.petebeegle.com`.
- TLS is enough: there is no server-side encryption, because that would need a
  key server. The gateway listens on the NAS loopback only, and the bucket is
  versioned so a bad write can be rolled back.
- The NAS itself is not backed up yet. Versioning does not cover losing the NAS.
- The gateway's keys and each root's `terraform.tfvars` live in 1Password, not
  on the NAS, so losing the NAS does not lose both state and inputs.

## Observability is in Git

- Grafana, Mimir, Loki, Alloy, dashboards, alert rules and Discord alert routing
  are changed in this repo and reconciled by Flux. Live edits are for
  investigation only.
- Dashboards and alert rules refer to the datasource UIDs `prometheus` (Mimir)
  and `loki`, never display names.
- Metrics scraping is opt-in: a Service or pod needs `prometheus.io/scrape:
  "true"` (plus `prometheus.io/port` and `prometheus.io/path` when they differ
  from the defaults). Pod logs are collected regardless.
- Alert delivery goes Grafana, then `pretty-discord-alerts`, then Discord. When
  alert state and Discord disagree, check both ends.

## Helm validates every chart's values schema, except immich's

- HelmReleases keep Helm's values-schema validation on. The only exception is
  immich, which sets `disableSchemaValidation: true` under both `install` and
  `upgrade`. helm-controller reads the two settings separately, so both are set.
  `tools/tests/test_helm_schema_validation.py` holds the list of exceptions.
- Since Helm v4.3.3 and v3.22.2
  ([GHSA-93vf-7wpc-3qjq](https://github.com/helm/helm/security/advisories/GHSA-93vf-7wpc-3qjq)),
  Helm refuses any schema `$ref` that points outside the chart. There is no
  flag to allow them, only `--skip-schema-validation`. The immich chart
  (0.13.x) points its schema at the bjw-s `common` schema on
  raw.githubusercontent.com, so with schema validation on it cannot be
  templated, installed or upgraded. That breaks CI's Flux render (flux-local
  turns either setting into `--skip-schema-validation`), and it would break
  production once helm-controller embeds Helm v4.3.3 (v1.7.3, Flux v2.10.2).

**Why.** Upstream has not inlined the schema yet
([immich-charts#428](https://github.com/immich-app/immich-charts/issues/428)).
Skipping the check for one chart costs less than holding CI and Flux on a Helm
with a known SSRF, or holding immich on 0.12.x, which has no schema. immich's
values are still checked: CI renders them, and `dev-smoke` deploys and tests
them. What is lost is early rejection of a misspelled or misplaced key.

**Rules out.** Turning schema validation off for other releases to get past a
render failure. Remove immich's exception, and its entry in the test, once a
chart release ships a self-contained schema.
