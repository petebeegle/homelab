# CI Runner

The self-hosted runner `homelab-dev` runs every job that touches the development
cluster (`dev-smoke`'s `smoke` job, `dev-cleanup`). It lives in **production**, so it
can test and restore development from outside. Why: [decisions](../decisions.md#changes-go-through-pull-requests-and-the-check-is-the-evidence).

| Piece | Where |
|-------|-------|
| Actions Runner Controller | `kubernetes/infra/controllers/arc`, namespace `arc-systems` (production) |
| Runner scale set, policy, 1Password items | `kubernetes/apps/ci-runner`, namespace `ci-runner` (production) |
| The account it acts as in development | `kubernetes/apps/dev-runner` (development): ServiceAccount `dev-runner`, its Roles, and the `dev-runner-token` Secret |
| How jobs get the development kubeconfig | `.github/actions/dev-kubeconfig`, from the file named by `DEV_CLUSTER_KUBECONFIG` |
| The runner image | `tools/ci/runner-image`, built and pushed as `ghcr.io/petebeegle-lab/homelab-dev-runner:latest` by `.github/workflows/runner-image.yml` on merge |

One ephemeral runner pod at a time (`maxRunners: 1`); that is the lock that keeps
smoke runs from overlapping in the shared development cluster.

The scale set and the dev probe pull the image by digest
(`:latest@sha256:...` in `app.yaml` and `dev-probe.yaml`), so a push changes
nothing until that digest changes in Git. After a runner image change merges,
Renovate proposes the new digest in a PR; merging it rolls the runner. Bump
both files together: a test requires them to match.

The pinned image is still the last one built under `ghcr.io/petebeegle`: packages
did not move with the repository. Renovate sees no new digests there. After the
first build under `petebeegle-lab`, make that package public, then point both
files and the test at it.

## What fences it

- **No production credentials.** `automountServiceAccountToken: false`, and the app
  grants no RBAC.
- **Development access is narrow.** The mounted kubeconfig is the `dev-runner`
  account: it can manage Flux GitRepositories and Kustomizations and read pods, and
  cannot read secrets, delete namespaces or change RBAC.
- **Egress is allow-listed.** `CiliumNetworkPolicy ci-runner-egress` denies everything
  except DNS, GitHub, `registry.npmjs.org`, development's API server
  (`192.168.30.170:6443`) and internal gateway (`192.168.30.225:443`). Production's
  gateways are Cilium's Envoy, so a request to a production route gets
  `403 Access denied` from Envoy, not the app. A job that needs a new host fails with
  a connection timeout; add the host to the policy deliberately.

## Check it

```sh
export KUBECONFIG=~/.kube/homelab-production.config
kubectl -n flux-system get kustomization arc app-ci-runner
kubectl -n ci-runner get onepassworditem,autoscalingrunnerset
kubectl -n arc-systems get pods     # controller and the homelab-dev listener
```

A queued job that never starts usually means the listener is not running or the
GitHub App item did not sync.

## Alerts

Grafana rule group `ci-runner` (`kubernetes/infra/monitoring/grafana/alerting/alert-rules-ci-runner.yaml`):

| Alert | Fires when | Start with |
|-------|-----------|------------|
| CI Runner Controller Unavailable | `arc-gha-rs-controller` has unavailable replicas for 10 minutes | `kubectl -n arc-systems get deploy,pods`; `flux get kustomization arc` |
| CI Runner Listener Down | no `homelab-dev-*-listener` pod Running for 15 minutes | controller logs; the `ci-runner-github-app` OnePasswordItem |
| Development Cluster Unhealthy | no `DEV_PROBE status=ok` line for 45 minutes | the latest probe line (below) says which check failed |

`dev-probe` (`kubernetes/apps/ci-runner/dev-probe.yaml`) runs every 10 minutes under
the runner's network policy and `dev-runner` account. It checks development's API
server (`/readyz`), that every Flux Kustomization there is Ready, and that
`whoami.dev.lab.petebeegle.com` answers 200. It tries for up to a minute, because Flux
marks a Kustomization not Ready for a few seconds on every routine reconcile, then logs
one line with the last result:

```logql
{namespace="ci-runner", app="dev-probe"} |= "DEV_PROBE"
```

e.g. `DEV_PROBE status=failed api=ok kustomizations_not_ready=2 route=200`. The 45-minute
window rides out an infrastructure smoke test briefly un-readying development.

`dev-heartbeat` (GitHub-hosted) stays: it goes red when nothing on the runner has
succeeded for 12 hours, and it is the only watcher that still works when production,
and so this alerting, is down.

## Leftovers to look for

- **`base-smoke/pr-<N>` and `pr-smoke/pr-<N>` branches.** The base and app smoke
  jobs publish one per run and delete it in an `always()` step. One left behind
  (the runner pod was killed) is harmless; delete it with
  `gh api -X DELETE repos/petebeegle-lab/homelab/git/refs/heads/<branch>`.
- **An unfinished base smoke restore in development.** `kubectl -n flux-system
  get kustomization flux-system` still has the annotation `homelab.dev/base-smoke`
  (suspended or not). `dev-cleanup` and every smoke run restore it after an hour;
  to do it now, run
  `python3 tools/development/base_smoke.py --kubeconfig ~/.kube/homelab-development.config --recover-stale --max-age-seconds 0`.

## Rotate the development credentials

The runner's development access is the `dev-runner-token` Secret in development,
copied into the "cluster production" vault as the Document item
`dev-runner-kubeconfig` (file name `kubeconfig`). To rotate:

1. Delete the Secret in development; Flux recreates it with a new token:
   `kubectl --kubeconfig ~/.kube/homelab-development.config -n dev-runner delete secret dev-runner-token`
2. Build a kubeconfig from it into an ignored path (server
   `https://192.168.30.170:6443`, the Secret's `ca.crt` and `token`), without
   printing it, and replace the 1Password document's file.
3. The operator refreshes the production Secret within its polling interval (two
   hours), or annotate the `dev-runner-kubeconfig` OnePasswordItem in `ci-runner` to
   refresh it now. The next runner pod mounts the new file.

The GitHub App credentials are the `github_arc` item in the same vault.
