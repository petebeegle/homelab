---
status: current
scope:
  - development-cluster
  - terraform
  - flux
authority: operational
created: 2026-05-14
last_verified: 2026-08-01
---

# Development Cluster

Use this runbook to create, bootstrap, test, and clean up the dedicated development cluster.

## Shape

- Terraform root: `terraform/development`
- Flux entrypoint: `kubernetes/clusters/development`
- Cluster name: `homelab-development`
- Endpoint: `https://192.168.30.170:6443`
- Default node: VM `170` on `pve04`, IP `192.168.30.170`, single schedulable control-plane node, 4 CPU, 24576 MB memory, 180 GB disk
- Domain: `dev.lab.petebeegle.com`
- LoadBalancer pools: internal `192.168.30.224/28`, external `192.168.40.224/28`
- Gateway IPs: internal `192.168.30.225`, passthrough `192.168.30.226`, external `192.168.40.225`, external passthrough `192.168.40.226`
- ACME: trusted Let's Encrypt production issuance through the shared Cloudflare issuer

The development base intentionally includes CRDs, Cilium, cert-manager/certs, Gateway API, NFS CSI, the direct-auth 1Password Operator, whoami, and the development Homepage deployment at `homepage.${cluster_domain}`. In the live development cluster, that resolves to `https://homepage.dev.lab.petebeegle.com`. 1Password Connect is not deployed. Authentik, games/media apps, Cloudflare tunnels, Renovate, VPN, and the full monitoring stack are omitted to keep the single-node cluster resource-conscious and to avoid production-only secrets or traffic paths unless a test explicitly needs them.

## Local Tfvars

Do not commit `terraform/development/terraform.tfvars`; it is ignored by Git.

Start from the shared secret/config values already used by production, but do not copy production `nodes` into development unless you are intentionally overriding the default development VM:

```sh
awk '
BEGIN { skip=0; depth=0 }
/^[[:space:]]*nodes[[:space:]]*=/ {
  skip=1
  depth=gsub(/\[/,"[")-gsub(/\]/,"]")+gsub(/\{/,"{")-gsub(/\}/,"}")
  next
}
skip {
  depth+=gsub(/\[/,"[")-gsub(/\]/,"]")+gsub(/\{/,"{")-gsub(/\}/,"}")
  if (depth<=0) skip=0
  next
}
{ print }
' terraform/production/terraform.tfvars > terraform/development/terraform.tfvars
```

If you override `nodes`, keep the development node unique from production. The default is the single `192.168.30.170` control-plane VM.

Keep `kubernetes_version` at a version supported by `talos_version`. It defaults to `v1.35.0` so Talos machine configuration generation and bootstrap Cilium rendering stay pinned instead of following newer Terraform provider defaults.

## Terraform Apply

Codex may run Terraform and Flux commands against the development cluster for validation and repair. Keep production GitOps-first and do not apply production Terraform for development validation. Any development live change that fixes or validates behavior must still be made durable through tracked repository changes.

```sh
cd terraform/development
terraform init
terraform plan
terraform apply
```

If `terraform apply` fails because Talos rejects a Kubernetes version as too new, check `talos_version` and `kubernetes_version` together before retrying. Do not work around this with live-cluster edits; update the Terraform variables and re-apply through Git.

The Talos bootstrap module intentionally renders Cilium with a Terraform-only values overlay that disables Hubble, Hubble Relay, and Hubble UI. This keeps the inline bootstrap manifest deterministic by avoiding Helm-generated TLS Secrets marked as non-idempotent. Flux later reconciles the full Cilium install from `kubernetes/infra/network/cilium/values.yaml`, including the Hubble settings used by the cluster.

The `terraform_data.bootstrap_script` provisioner runs the script file: `interpreter = ["/usr/bin/env", "bash"]` with `command = abspath(".../flux-install.sh")`. Two other forms fail:

- Terraform's default `/bin/sh` fails with `set: Illegal option -o pipefail`, because the script is Bash.
- Passing the script's text (`command = file(...)`) to `bash -c` fails with `BASH_SOURCE[0]: unbound variable`, then `install-flux-bootstrap-secrets.sh: No such file or directory`, because the script finds its sibling through its own path.

`tools/tests/test_flux_install.py` holds both roots to the working form.

The Talos bootstrap module writes cluster-specific operator files by default:

- kubeconfig: `~/.kube/homelab-development.config`
- talosconfig: `~/.talos/homelab-development.config`

Use them explicitly when inspecting the cluster:

```sh
export KUBECONFIG=~/.kube/homelab-development.config
export TALOSCONFIG=~/.talos/homelab-development.config
```

For development checks, source the opt-in shortcuts and use `kd` or `fd` without changing the shell's active `KUBECONFIG`:

```sh
. scripts/kube-aliases.sh
kd get nodes -o wide
fd get kustomizations
```

## Flux Bootstrap

The development Terraform root runs the shared bootstrap script with
`FLUX_BOOTSTRAP_PATH=./kubernetes/clusters/development`. Like production's, it
installs only `onepassword-system/onepassword-service-account-token` (see the
secrets entry in [decisions](../decisions.md)).

Before applying development Terraform:

- Create a development-only vault and a read-only service account that can read
  only that vault.
- Store the service-account token in an administrator-accessible bootstrap item.
  The default non-secret reference is
  `op://cluster bootstrap/onepassword-development-operator/credential`; override
  `onepassword_service_account_token_ref` in ignored development tfvars if the
  item has a different path.
- Authenticate the `op` CLI as a human who can read the bootstrap item. Do not
  put the token itself in tfvars or an environment variable.

The helper runs `op read` into a mode-0600 temporary file, applies the token with
`kubectl --from-file`, and removes the file on exit. It does not pass the token
through Terraform state, Git, command arguments, or output.

For a manual bootstrap or an existing development cluster, install the
1Password token before pointing Flux at the development entrypoint:

```sh
export KUBECONFIG="$HOME/.kube/homelab-development.config"
export OP_SERVICE_ACCOUNT_TOKEN_REF='op://cluster bootstrap/onepassword-development-operator/credential'
terraform/scripts/install-flux-bootstrap-secrets.sh

flux bootstrap github \
  --owner="$GITHUB_USER" \
  --repository=homelab \
  --branch=main \
  --path=./kubernetes/clusters/development \
  --personal
```

After bootstrap, check the base:

```sh
fd get kustomizations
kd -n onepassword-system get helmrelease onepassword-operator
kd -n onepassword-system get deployment onepassword-connect-operator
kd get nodes -o wide
kd get gateway -n gateway
kd get httproute -A
```

The official Helm chart is named `connect`, but this repository pins chart
`2.4.1` with `connect.create=false`, `operator.create=true`, and
`operator.authMethod=service-account`. A rendered Connect API or Sync workload
is a validation failure.

## 1Password Development Canary

Create a disposable Login item named `k8s--onepassword-system--canary` in the
development vault with a non-empty built-in `password` field. Do not reuse an
application credential: the verifier intentionally rotates this field with the
CLI's password generator, so no replacement value appears in command arguments.

Run the canary only after the development branch/base has reconciled:

```sh
python3 tools/development/verify_onepassword_operator.py \
  --vault "cluster development" \
  --item k8s--onepassword-system--canary \
  --slug onepassword-dev-foundation \
  --kubeconfig "$HOME/.kube/homelab-development.config" \
  --timeout 10m
```

The verifier resolves vault and item IDs, substitutes them into a manifest sent
to `kubectl` on standard input without writing it to Git or disk, applies a
temporary `OnePasswordItem` and Deployment, and waits for:

- the development operator Flux Kustomization and HelmRelease to be Ready;
- `OnePasswordItem/onepassword-canary` to report `Ready=True`;
- the generated Secret and consuming pod to have metadata;
- the Secret `resourceVersion` and pod UID to change after rotation.

Only resource versions and pod UIDs are printed. The verifier never requests or
prints Kubernetes Secret data. It deletes
`onepassword-canary-<slug>` in a `finally` path; use `--keep` only for debugging,
then remove the namespace explicitly:

```sh
kubectl --kubeconfig "$HOME/.kube/homelab-development.config" \
  delete namespace onepassword-canary-onepassword-dev-foundation
```

Deleting a `OnePasswordItem` deletes its generated Kubernetes Secret, so treat
that operation as destructive outside this disposable namespace. Do not remove
the operator service-account token during an outage test. If 1Password is
unavailable, an existing generated Secret should remain while refreshes stop;
the controlled outage proof is part of the later development cutover phase.

## Branch Environments

Branch environments are for app-scoped validation on the development cluster. Use `branch_slug` for all uniqueness and route hostnames:

```text
<app>-${branch_slug}.dev.lab.petebeegle.com
```

Use `tools/development/verify_branch_deploy.py` as the canonical path for future branch validation. The tool loads JSON smoke profiles from `tools/development/smoke-profiles/`, renders the matching activation template, applies it directly to the development cluster, forces Flux reconciliation, checks the branch namespace and active pods, runs profile resource checks, and then removes the temporary branch Flux resources unless `--keep` is set. Automated profiles currently cover `whoami`, `jellyfin`, `home-assistant`, `homepage`, `immich`, `nexus` and `pihole`.

The `whoami` profile checks the branch namespace, branch Flux Kustomization readiness, active pods, Service, and HTTPRoute. The `jellyfin` profile checks the branch namespace, branch Flux Kustomization readiness, HelmRelease readiness, active pods, config PVC binding on `nfs-csi-storage`, Service, HTTPRoute, and an in-cluster HTTP probe for the Jellyfin web shell. The `home-assistant` profile checks the branch namespace, branch Flux Kustomization readiness, active pods, config PVC binding on `nfs-csi-storage`, Service, HTTPRoute, and an in-cluster HTTP probe for the Home Assistant web shell. The `homepage` profile checks the branch namespace, active pods, Service, HTTPRoute, and an in-cluster HTTP probe for the dashboard shell. The `immich` profile checks the branch namespace, 1Password-backed app secrets, HelmRelease readiness, NAS media PVC binding, Service, HTTPRoute, and an in-cluster Immich API ping. The `nexus` profile checks the branch namespace, branch Flux Kustomization readiness, the stand-in's pods, Services and HTTPRoutes, the web shell, and `/service/rest/v1/status/writable`, which answers 200 without credentials only when Nexus can read and write its database. (Repository listing needs credentials from Nexus 3.98.) An `httpProbes` entry without `bodyRegex` checks for 2xx only. The stand-in has no Docker connectors (Terraform creates those on the real NAS Nexus), so the Docker routes are checked for acceptance only. The `pihole` profile checks the branch namespace, branch Flux Kustomization and HelmRelease readiness, the web and DNS Services, the HTTPRoute, the admin login page, and `/api/info/login`, which reports `"dns": true` only while Pi-hole's DNS resolver is running.

Activation templates are in `kubernetes/clusters/development/branches/`, and branch-aware app payload overlays live under paths such as `kubernetes/apps/whoami/branch/` and `kubernetes/apps/jellyfin/branch/`. The cluster-layer template creates the Flux `GitRepository` and `Kustomization` that point at a branch; the app overlay is the rendered workload payload that Flux applies after substituting `${branch_slug}`. The templates are not referenced from the live development entrypoint and are suspended by default. The verification tool fills `branch_name` and `branch_slug`, sets both Flux objects to `suspend: false`, and applies the rendered activation temporarily.

### Dev-First Requirement

Run covered cluster-affecting changes through the development cluster before production-oriented PR completion. Covered changes include Kubernetes manifests, Terraform, Flux wiring, Gateway routes, storage, secrets references, branch overlays, and app behavior. Docs-only and purely local tooling changes do not require live development validation unless they alter cluster behavior.

Use the matching branch verifier profile when it fits the change, such as `--app whoami` or `--app jellyfin`. Use manual development smoke evidence for apps without automated profiles. Add `--include-cluster-base` for shared cluster base changes before app acceptance. Production remains GitOps-first; development live validation is evidence, not a substitute for durable repository changes.

If the development cluster, kubeconfig, staged development secrets, or required credentials are unavailable, record `smoke_profile: none` with the blocker, substitute checks, and any follow-up needed. Do not treat an actual development validation failure as an exception; fix the change and rerun validation before production-oriented completion.

### Live App Acceptance

Prerequisites:

- The development cluster exists and the base Flux path is healthy.
- `terraform`, `kubectl`, and `flux` are installed locally.
- The default kubeconfig exists at `~/.kube/homelab-development.config`, or pass `--kubeconfig <path>`.
- Ignored development Terraform vars are staged into the clone that runs smoke
  when Terraform preflight may run:
  `.codex/scripts/prepare_development_smoke_secrets.sh <implementation>
  [.codex/tmp/worktrees/<implementation> ...]`.
- The branch named by `--branch` is available on origin. Use `--push` to push the current HEAD to origin as that branch before activation.
- `--slug` is deterministic and DNS-safe: lowercase letters, numbers, and hyphens; starts and ends with an alphanumeric character; and is short enough for the selected app's `${app}-${branch_slug}` Kubernetes names.

Normal live verification for whoami:

```sh
python3 tools/development/verify_branch_deploy.py --app whoami --branch codex/example-change --slug example-change --push
```

Normal live verification for Jellyfin:

```sh
python3 tools/development/verify_branch_deploy.py --app jellyfin --branch codex/jellyfin-change --slug jellyfin-change --push
```

Normal live verification for Homepage:

```sh
python3 tools/development/verify_branch_deploy.py --app homepage --branch codex/homepage-change --slug homepage-change --push
```

Normal live verification for Home Assistant:

```sh
python3 tools/development/verify_branch_deploy.py --app home-assistant --branch codex/home-assistant-change --slug home-assistant-change --push
```

Run Terraform apply first when the development cluster base may need to be created or repaired:

```sh
python3 tools/development/verify_branch_deploy.py --app whoami --branch codex/example-change --slug example-change --push --terraform-apply
```

Include a sequential development base reconcile from the target branch when validating cluster-scoped changes before the branch app test:

```sh
python3 tools/development/verify_branch_deploy.py --app whoami --branch codex/example-change --slug example-change --push --include-cluster-base
```

With `--include-cluster-base`, the tool temporarily points the development `flux-system` GitRepository at `--branch`, reconciles the root `flux-system` Kustomization, re-pins the source to the branch, reconciles `crds`, `onepassword-operator`, `cert-manager`, `nfs-csi`, `cilium`, `certs`, `gateway`, and `app-whoami` in order, waits for active pods across the cluster to report Ready, and restores the `flux-system` GitRepository to `main` even when validation fails.

Use a custom kubeconfig:

```sh
python3 tools/development/verify_branch_deploy.py --app whoami --branch codex/example-change --slug example-change --push --kubeconfig ~/.kube/alternate-development.config
```

Keep the branch environment for debugging:

```sh
python3 tools/development/verify_branch_deploy.py --app whoami --branch codex/example-change --slug example-change --push --keep --timeout 20m
```

`--timeout` (default 10m) bounds each wait. The waits for the app's Kustomization,
HelmReleases and pods run in 30-second slices and fail early when a container in
the app's namespace has stayed in `ImagePullBackOff`, `ErrImagePull`,
`CrashLoopBackOff`, `CreateContainerConfigError`, `CreateContainerError` or
`InvalidImageName` for 90 seconds; the error names the pod and the reason. A
broken image fails in about two minutes instead of the whole timeout.

When `--keep` is not set, cleanup is attempted after activation even if verification fails. Cleanup deletes the branch `Kustomization`, waits for the branch namespace to be pruned, and then deletes the branch `GitRepository`. If `--keep` is set, manually delete the Flux resources and confirm the namespace is gone before reusing the slug:

```sh
kubectl --kubeconfig ~/.kube/homelab-development.config -n flux-system delete kustomization.kustomize.toolkit.fluxcd.io/branch-whoami-example-change
kubectl --kubeconfig ~/.kube/homelab-development.config wait namespace/whoami-example-change --for=delete --timeout=10m
kubectl --kubeconfig ~/.kube/homelab-development.config -n flux-system delete gitrepository.source.toolkit.fluxcd.io/branch-example-change
```

This proves that the pushed branch can be fetched by Flux, the selected app branch overlay can reconcile on the development cluster, the branch namespace exists, at least one branch app pod is active, active branch app pods report Ready, and the selected profile checks pass. For `whoami`, that includes Service existence and an HTTPRoute with `Accepted` and `ResolvedRefs`. For `jellyfin`, that also includes HelmRelease readiness, config PVC binding, and an in-cluster Jellyfin web-shell probe. For `home-assistant`, that includes config PVC binding and an in-cluster Home Assistant web-shell probe. Without `--include-cluster-base`, it does not prove production readiness, cross-app behavior, cluster-scoped changes, public Cloudflare routing, or apps without a selected smoke profile.

### Touched-App Smoke Matrix

For each implementation that changes app behavior, manifests, Gateway routing, storage, secrets references, or branch overlays, list touched apps in the implementation plan or PR summary and choose one smoke path per app:

| Change type | Minimum development validation evidence |
| --- | --- |
| Branch overlay only | Render the branch overlay locally; when supported, run `verify_branch_deploy.py` for the app profile. |
| Workload, Service, or route | Confirm workload readiness, Service presence, and `HTTPRoute` or `TLSRoute` attachment in a development branch namespace. |
| PVC or storage | Confirm PVC binds with `nfs-csi-storage`, the pod mounts it, and cleanup removes branch PVCs unless retained for debugging. |
| Secret reference | Confirm referenced Secret names render correctly and required staged development secrets exist; do not log secret values. |
| Cluster-scoped base dependency | Run a sequential development base reconcile with `--include-cluster-base`, then run the app smoke if an app is affected. |
| Public or external exposure | Confirm the Gateway route attaches and record any Cloudflare, WireGuard, or out-of-cluster dependency that development cannot fully prove. |

### Smoke Profiles

Smoke profiles are JSON files under `tools/development/smoke-profiles/`. A profile names the app, branch GitRepository, activation template, expected namespace, route URLs for browser handoff, Services, routes, PVCs, HelmReleases, app-specific probes, and any other checks the verifier can run consistently for that app.

Supported profile fields:

| Field | Meaning |
| --- | --- |
| `routeUrls` | External branch URLs, usually under `dev.lab.petebeegle.com`, that can be printed for browser or Playwright smoke handoff. |
| `browser` | Optional `{spec, urlEnv}`: the `tests/browser/tests/<spec>` Playwright file and the environment variable that receives the first rendered `routeUrls` entry. Used by `--browser`. |
| `checks.kustomizations` | Flux `Kustomization` names in `flux-system` that must reach Ready. |
| `checks.helmReleases` | HelmRelease names in the profile namespace that must reach Ready. |
| `checks.services` | Service names in the profile namespace that must exist. |
| `checks.httpRoutes` | HTTPRoute names in the profile namespace that must have one parent with `Accepted=True` and `ResolvedRefs=True`. |
| `checks.tlsRoutes` | TLSRoute names in the profile namespace that must have one parent with `Accepted=True` and `ResolvedRefs=True`. |
| `checks.secretRefs` | Kubernetes Secret names in the profile namespace that must exist; the verifier does not request or print Secret data. |
| `checks.pvcs` | PVC names and optional `storageClass` expectations. |
| `checks.httpProbes` | In-cluster HTTP probes against profile Services. |

Print the rendered route URLs without applying anything to the cluster:

```sh
python3 tools/development/verify_branch_deploy.py --app whoami --branch codex/example-change --slug example-change --print-route-urls
```

When a profile exposes `routeUrls`, browser smoke can use those rendered URLs as the Playwright target under `dev.lab.petebeegle.com`. Profiles with a `browser` block can run it in the same command with `--browser`: it runs after the cluster-side assertions and before cleanup, and it fails closed (missing Playwright, browser, or spec is reported as unverified before anything is activated). Record screenshots and traces only for failed browser smoke attempts and attach the failure artifact path in implementation evidence.

### Current Profile Coverage And Gaps

| App or stack | Development profile status | Notes |
| --- | --- | --- |
| `whoami` | Automated | Branch overlay is isolated by `${branch_slug}` and verifies Flux Kustomization, namespace, pods, Service, and HTTPRoute. |
| `jellyfin` | Automated | Branch overlay is isolated by `${branch_slug}` and verifies Flux Kustomization, HelmRelease, PVC, Service, HTTPRoute, and web-shell probe. |
| `home-assistant` | Automated | Branch overlay is isolated by `${branch_slug}` and verifies Flux Kustomization, PVC, Service, HTTPRoute, and web-shell probe. |
| `nexus` | Automated | Production Nexus runs on the Synology NAS; `kubernetes/apps/nexus/branch/` is a development stand-in at the pinned image version. PR smoke proves a stand-in change (usually a Renovate image bump) boots and serves. Changes to `terraform/external/nexus` are not covered. |
| `pihole` | Automated | Branch overlay deploys production's chart and values into `pihole-${branch_slug}`. An appended post-render patch makes the DNS Service a ClusterIP (development never claims production's DNS LoadBalancer address) and makes the admin password Secret reference optional, since development's vault has no pihole item; Pi-hole then assigns itself a random password. DNS resolution over port 53 is not probed. |
| `foundryvtt` | Gap | Production app requires the 1Password-managed Foundry credential/license Secret and persistent data PVC. Use `tools/foundry_bluegreen.py dev-rehearse`, which applies a fixture on demand, for deployment mechanics; add a real branch smoke only with safe development secrets and storage expectations. |
| `immich` | Automated | Branch overlay deploys production's chart and values into `immich-${branch_slug}`, with Secrets redirected to development's 1Password items, an in-cluster API ping and a config-loaded probe. It requires development base reconciliation for `local-path-provisioner`, `cloudnative-pg`, `nfs-csi`, and `gateway`. |
| `authentik` | Gap | Lives under `kubernetes/infra/authentik`, depends on production-only 1Password secrets and infra-level dependencies, and is not part of the current development app branch overlay model. |
| `monitoring`/Grafana | Gap | Lives under `kubernetes/infra/monitoring`, spans multiple namespaces and Grafana operator resources, and requires production-only Grafana credentials/env secrets. Use monitoring-specific validation until a dedicated development infra profile exists. |

### Synthetic Smoke Source Audit

There are two Playwright smoke source trees: `tests/smoke` for local/manual smoke and `kubernetes/apps/synthetics/smoke` for the in-cluster synthetics workload. They are not currently exact mirrors. The in-cluster tree includes `run-smoke.sh`, summary reporter code, unit tests, and a Home Assistant route case that the local tree does not contain. Until a generation or mirror check exists, update both trees intentionally or record why only one tree changed.

Document one of:

- `smoke_profile: whoami` with the exact `verify_branch_deploy.py` command and result.
- `smoke_profile: jellyfin` with the exact `verify_branch_deploy.py` command and result.
- `smoke_profile: manual` with commands and observations for the touched app.
- `smoke_profile: none` with the reason, such as docs-only, local-only, unavailable development cluster or credentials, missing app branch overlay that cannot be safely emulated manually, or production-only integration.

An exact-`HEAD` smoke report should include:

- implementation name, app name, branch, branch slug, and exact commit SHA tested;
- smoke profile name or documented exception;
- whether `--push`, `--terraform-apply`, `--include-cluster-base`, or `--keep` was used;
- readiness, route, storage, secret reference, and app-specific probe results that apply to the app;
- cleanup status, including any namespaces, Flux resources, or PVCs intentionally left behind;
- timestamp and kubeconfig or context used, without secret contents.

If a smoke report names a different `HEAD` than the branch under review, treat it as stale. Rerun the smoke, record why rerun was impossible, or explicitly mark the stale report as ignored. Remove or supersede stale local reports before handoff so the verifier does not mistake them for current evidence.

Local manifest verification does not require pushing a branch:

```sh
export branch_slug=example
export cluster_domain=dev.lab.petebeegle.com
kubectl kustomize kubernetes/apps/whoami/branch | flux envsubst --strict
kubectl kustomize kubernetes/apps/jellyfin/branch | flux envsubst --strict

kubectl kustomize kubernetes/clusters/development

cp kubernetes/clusters/development/branches/whoami-template.yaml /tmp/whoami-branch.yaml
perl -0pi -e 's/\$\{branch_name\}/my-branch/g; s/\$\{branch_slug\}/example/g' /tmp/whoami-branch.yaml
flux build kustomization branch-whoami-example \
  --path=./kubernetes/apps/whoami/branch \
  --kustomization-file=/tmp/whoami-branch.yaml \
  --dry-run
```

The live branch environment path does require a pushed branch when Flux reconciles it, because the in-cluster `GitRepository` source fetches from GitHub. For local-only experiments, use `kubectl diff --server-side --dry-run=server -k <path>` or `kubectl apply --server-side --dry-run=server -k <path>` against the development cluster instead of unsuspending the branch `GitRepository`.

## Gateway Environment Overlays

The shared gateway base at `kubernetes/infra/network/gateway` must stay environment-neutral: only `${cluster_domain}`, `*.${cluster_domain}`, `${wildcard_cert_name}`, and shared Gateway plumbing belong there. Production-only hostnames, certificates, listeners, and redirects such as Synology, Proxmox, and Unifi belong in additive overlays under `kubernetes/clusters/production/overlays/gateway`. The development cluster points directly at the shared base so local renders do not need deletion patches for production-only Gateway state.

## Cluster-Scoped Testing

Test cluster-scoped changes sequentially on the development base. CRDs, controllers, Gateway API shared objects, storage classes, and other cluster-wide resources should not be tested in parallel branch environments because they share reconciliation and ownership boundaries. Use `--include-cluster-base` with the branch verifier when the target branch changes shared development base resources and the branch app acceptance should run after that live base reconcile.

Use `--include-cluster-base` when the implementation changes resources under `kubernetes/clusters/development`, shared CRDs, controller installs, Gateway base objects, Cilium, cert-manager, NFS CSI, Flux dependency ordering, or any app dependency that must exist before a branch overlay can be meaningful. Do not use it for docs-only changes or isolated app overlay edits where the development base from `main` is already sufficient.

## Cleanup

Remove app branch activations by deleting their cluster-layer Flux manifests and allowing Flux to prune them. Confirm namespaces and PVCs are gone before reusing a `branch_slug`.

For kept or failed branch smokes, record cleanup status in the smoke report. Before reusing a slug, delete stale branch `Kustomization` and `GitRepository` objects, wait for the branch namespace to disappear, and check for leftover PVCs or app-owned resources. If cleanup fails, leave the evidence visible to the verifier with the resource names and reason.

To retire the whole development cluster:

```sh
cd terraform/development
terraform destroy
```

Then remove or archive the local operator files if they are no longer needed:

```sh
rm -f ~/.kube/homelab-development.config ~/.talos/homelab-development.config
```
