---
status: current
scope:
  - renovate
  - dependency-management
created: 2026-05-16
last_verified: 2026-11-27
---

# Renovate

Renovate runs in the `renovate` namespace. `kubernetes/apps/renovate/app.yaml`
lists the repositories it updates, and its token needs access to each of them.
Each repository's own `renovate.json` holds its policy. The rest of this page is
about this repository's.

## Flux Updates

Flux component updates found in
`kubernetes/clusters/**/flux-system/gotk-components.yaml` are grouped into a
single `fluxcd` pull request. Generated `gotk-*.yaml` files are ignored by
yamllint at the top-level `.yamllint.yaml` ignore scope; Kubernetes render and
schema validation still run against the cluster kustomizations.

## Terraform Docs

Terraform dependency updates run
`./tools/renovate/update-terraform-docs.sh` as a Renovate post-upgrade task. The
script refreshes Terraform READMEs containing `<!-- BEGIN_TF_DOCS -->` with
pinned `terraform-docs` v0.23.0, matching CI and pre-commit expectations.

The self-hosted Renovate app allows only this exact command for Terraform docs
regeneration. The script uses an existing `terraform-docs` only when it is
v0.23.0; otherwise it downloads the pinned linux-amd64 release into a temporary
directory and removes it before exiting.

## Auto-merge

One `packageRules` entry in `renovate.json` auto-merges minor, patch and digest
updates, and only in directories that development deploys: the smoke-tested
apps' manifests and branch overlays, and the infrastructure a development Flux
Kustomization renders. `dev-smoke` therefore deploys and tests every update it
can merge, through the `smoke` job (one app) or the `base` job (development's
platform). Everything else, including major updates, production-only
infrastructure, Terraform, workflows and Flux itself, stays manual.

- **Renovate merges, not GitHub.** `platformAutomerge` is off, so Renovate merges
  on a later run, and only when every check on the PR is green, `dev-smoke`
  among them (it is also a required check).
- **One run a day.** Renovate runs at 01:00 UTC, so an update merges at the
  earliest on the run after its checks finish. The rule sets
  `rebaseWhen: conflicted`: rebasing a branch only because it is behind `main`
  would replace a merge with a rebase on every run. Both the `smoke` and `base`
  jobs test the PR merged onto `main` as it is when they run.
- **No green without a test.** `tools/development/classify_pr.py` reports
  `automerge: true` when every changed file is inside the rule's paths. If such
  a `renovate/*` PR was not tested (an image bumped in two apps at once, say),
  the `dev-smoke` check fails. Test it by hand, then merge it yourself.
- **Adding a path.** `tools/renovate/tests/test_renovate_automerge.py` fails
  unless every file a pattern matches is reached by a development Kustomization
  or a smoke-tested branch overlay. Patterns are whole directories (`<dir>/**`).
  When an app gets `prSmoke: true`, add its directories to the rule.

## Keeping Renovate PRs green

Renovate edits version strings and, for some managers, lock files. It does not
run repo tooling (apart from the Terraform docs task above), so anything that
must change alongside a version has to be something Renovate already updates.
`tools/renovate/tests/test_renovate_config.py` enforces the rules below.

- **Terraform lock files.** Renovate updates a `.terraform.lock.hcl` only for a
  provider declared in a `.tf` file in the lock file's directory or below it.
  Providers declared only in `terraform/modules/*` got their constraint bumped
  while the root lock files stayed behind, and `terraform init` failed. Each
  root (`terraform/production`, `terraform/development`) therefore redeclares
  every provider its modules use, at the same exact version. When a module gains
  a provider, add it to each root that uses the module and run
  `terraform init -upgrade` there.
- **Playwright.** The runner image (`tools/ci/runner-image/Dockerfile`), the
  synthetics CronJob image and every `@playwright/test` pin (`tests/browser`,
  `tests/smoke`, `kubernetes/apps/synthetics/smoke`) are one `playwright`
  group, so they move in one PR. `ignorePaths` is set to `**/node_modules/**`
  because the `config:recommended` default ignores `**/tests/**`, which hid
  `tests/browser` and `tests/smoke` and left the synthetic smoke lock-file
  mirror out of step.
- **Generated docs.** `docs/architecture.md` replaces pinned refs in remote
  kustomize resources with `<ref>`, so a version bump does not make it stale.
  Keep version strings out of generated output.
- **Policy checks.** Checks read versions from the committed manifests instead of
  hardcoding them (for example `tools/policy/check_onepassword_operator_chart.sh`
  renders whatever chart version the HelmRelease pins).

An existing Renovate PR picks up a fix on `main` only when it is rebased: tick
its rebase checkbox, or let the next run recreate it.

Don't re-run a failed job on a Renovate PR to make it green. GitHub counts only
the newest run of each check, so the PR shows mergeable, but Renovate reads
every check run on the commit. It sees the old failure, treats the branch as
red, and never auto-merges. If an auto-merge PR stays open with every check
green, look for an earlier failed run on its head commit
(`gh api repos/petebeegle/homelab/commits/<sha>/check-runs`) and tick the rebase
checkbox, which gives it a new commit with one run per check.

## Run It By Hand

Renovate runs as a CronJob in the `renovate` namespace. To trigger a run now:

```sh
kubectl create job --from=cronjob.batch/renovate renovate-manual-run -n renovate
```

Delete the job afterwards. For a local dry run with a token:

```sh
docker run --rm \
  -e LOG_LEVEL="debug" \
  -e RENOVATE_CONFIG="$(cat renovate.json)" \
  renovate/renovate:<version> \
  --token "$TOKEN" --dry-run="true" petebeegle/homelab
```
