# Development Tools

`verify_branch_deploy.py` runs app-scoped development branch smoke checks from
profiles in `tools/development/smoke-profiles/`. It currently supports
`whoami`, `jellyfin`, `home-assistant`, and `homepage`.

For prerequisites, cleanup expectations, and how development validation fits the
implementation workflow, see
[Development Cluster](../../docs/runbooks/development-cluster.md).

Before running live smoke from an implementation or verifier clone, stage the
development Terraform vars from the main checkout into the clone that will run
the command:

```sh
.codex/scripts/prepare_development_smoke_secrets.sh example-change /workspaces/homelab-ideas/example-change
```

```sh
python3 tools/development/verify_branch_deploy.py --app whoami --branch codex/example-change --slug example-change --push
```

A local run plans `terraform/development` first, so it needs that root's ignored
`terraform.tfvars` (copy it into a worktree, or `tools/terraform/fetch_tfvars.sh development`)
and the S3 state keys (`. tools/terraform/state_keys.sh && load_state_keys`). It checks both
before doing anything and names whichever is missing.

The profile schema supports:

- `checks.kustomizations`: Flux `Kustomization` names in `flux-system` that must be Ready.
- `checks.helmReleases`: HelmRelease names in the profile namespace that must be Ready.
- `checks.services`: Service names that must exist.
- `checks.httpRoutes` and `checks.tlsRoutes`: Gateway API routes that must have `Accepted` and `ResolvedRefs` on one parent.
- `checks.secretRefs`: Kubernetes Secret names that must exist in the profile namespace. The verifier checks names only and does not request or print Secret data.
- `checks.pvcs`: PVC names and optional `storageClass` expectations.
- `checks.httpProbes`: in-cluster curl probes against Services.
- `routeUrls`: rendered external route URLs for browser or Playwright handoff.

Print route URLs without touching the cluster:

```sh
python3 tools/development/verify_branch_deploy.py --app whoami --branch codex/example-change --slug example-change --print-route-urls
```

Add `--ci` for non-interactive CI runs: it first checks that the development base (`flux-system` and `gateway` Kustomizations) is healthy, failing before anything is activated, and skips the Terraform step (a CI runner has no tfvars or Terraform state). Add `--browser` to also load the app's route in a real browser (Playwright) after the cluster-side checks and before cleanup. Only profiles with a `browser` block support it (currently Whoami); it fails closed if Playwright, its browser, or the spec is missing, and it checks that **before** activating anything:

```sh
python3 tools/development/verify_branch_deploy.py --app whoami --branch codex/example-change --slug example-change --browser
```

The Jellyfin profile verifies the branch namespace, Flux Kustomization and HelmRelease readiness, active pod readiness, config PVC binding on `nfs-csi-storage`, Service existence, HTTPRoute attachment, and an in-cluster HTTP probe against the Jellyfin web shell:

```sh
python3 tools/development/verify_branch_deploy.py --app jellyfin --branch codex/jellyfin-change --slug jellyfin-change --push
```

The Homepage profile verifies the branch namespace, active pod readiness, Service existence, HTTPRoute attachment, and an in-cluster HTTP probe against the dashboard shell:

```sh
python3 tools/development/verify_branch_deploy.py --app homepage --branch codex/homepage-change --slug homepage-change --push
```

The Home Assistant profile verifies the branch namespace, Flux Kustomization readiness, active pod readiness, config PVC binding on `nfs-csi-storage`, Service existence, HTTPRoute attachment, and an in-cluster HTTP probe against the Home Assistant web shell:

```sh
python3 tools/development/verify_branch_deploy.py --app home-assistant --branch codex/ha-change --slug ha-change --push
```

Use `--include-cluster-base` to first reconcile the development base from `--branch` in the known order and restore the `flux-system` GitRepository to `main` before the tool exits:

```sh
python3 tools/development/verify_branch_deploy.py --app whoami --branch codex/example-change --slug example-change --push --include-cluster-base
```

## 1Password Operator Canary

`verify_onepassword_operator.py` proves the development operator can synchronize
a disposable item and automatically restart a consuming Deployment. It resolves
vault and item IDs with an authenticated `op` CLI, waits for the Flux
Kustomization, HelmRelease, and `OnePasswordItem`, and reports only Kubernetes
metadata transitions. It never requests Kubernetes Secret data.

Create a disposable Login item with a non-empty built-in `password` field in
the development vault, then run:

```sh
python3 tools/development/verify_onepassword_operator.py \
  --vault "cluster development" \
  --item k8s--onepassword-system--canary \
  --slug onepassword-dev-foundation
```

The verifier rotates the disposable field and deletes its temporary namespace
even when validation fails. `--keep` retains that namespace for debugging;
delete it before reusing the slug. Do not use the verifier with a real
application item because rotation intentionally replaces the `password` field.
