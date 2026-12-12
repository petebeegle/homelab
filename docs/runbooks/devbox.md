# Dev box

An always-on copy of this repo's devcontainer that runs `claude remote-control`, so
Claude can be reached from the Claude app and can run development smoke tests while
your own computer sleeps. It lives in **production**, fenced like the
[CI runner](./ci-runner.md), and holds development credentials only. Why:
[decisions](../decisions.md#the-dev-box-runs-in-production-and-holds-development-credentials-only).

| Piece | Where |
|-------|-------|
| Image | `tools/devbox`: `.devcontainer` without docker-in-docker, plus Claude Code, tmux and Playwright's Chromium. Built on GitHub-hosted runners and pushed as `ghcr.io/petebeegle/homelab-devbox` by `.github/workflows/devbox-image.yml` on merge |
| Pod, volume, policy, 1Password item | `kubernetes/apps/devbox`, namespace `devbox` (production) |
| Flux | `app-devbox` in `kubernetes/clusters/production/apps/devbox.yaml`, its own Kustomization, so a change elsewhere does not restart the box |

## What fences it

- **No production credentials.** `automountServiceAccountToken: false`, no RBAC, and
  no production kubeconfig, talosconfig or Terraform credentials in the image or the
  volume. Do not add them: the box is reachable from the Claude app.
- **Development access is the CI runner's.** The mounted kubeconfig is the
  `dev-runner` account (`dev-runner-kubeconfig`), linked to
  `~/.kube/homelab-development.config`.
- **Egress is allow-listed.** `CiliumNetworkPolicy devbox-egress` denies everything
  except DNS, Anthropic's hosts, GitHub, npm, PyPI, development's API server and
  internal gateway. Nothing connects in: Remote Control dials out.
- **Unprivileged.** It runs as `vscode` (uid 1000) with no privilege escalation, so
  `sudo` does not work in the pod. Put tools in the image instead.

## Not a break-glass box

It runs on production, so a change that breaks production's networking, storage or
Flux can take it down, and it cannot reach production to fix it. Production repairs
stay on your own computer's devcontainer.

## Roll it out

1. Merge the change that adds it. `devbox-image.yml` pushes the image;
   `app-devbox` stays suspended.
2. In a follow-up PR, pin the image by digest in `deployment.yaml`
   (`:latest@sha256:...`) and remove `suspend: true` from `devbox.yaml`. A test
   refuses to resume it with an unpinned image. Renovate proposes later digests.
3. The pod starts and waits for the one-time setup below.

## One-time setup

The pod prints these steps and sleeps until `~/.devbox/ready` exists. The sign-ins
are saved on the volume, so this is needed again only if the volume is replaced or a
sign-in expires.

```sh
kubectl --kubeconfig ~/.kube/homelab-production.config -n devbox exec -it deploy/devbox -- bash
claude auth login        # choose the claude.ai subscription; API keys do not work with Remote Control
gh auth login            # HTTPS, a token that can push branches and open PRs on this repo
gh repo clone petebeegle/homelab /workspaces/homelab
cd /workspaces/homelab && claude remote-control   # accept "trust this folder" and "enable Remote Control", then Ctrl-C
touch ~/.devbox/ready
```

Within ten seconds the pod starts the Remote Control server, named `homelab devbox`,
and it shows in the Claude app. Each session gets its own worktree
(`--spawn worktree`).

## Use it

- Smoke tests: `python3 tools/development/verify_branch_deploy.py --kubeconfig ~/.kube/homelab-development.config ...`
  as in [the development cluster runbook](./development-cluster.md).
- See the server's screen: `kubectl -n devbox attach -it deploy/devbox` (detach with
  Ctrl-P Ctrl-Q, not Ctrl-C).
- Restart it: `kubectl -n devbox rollout restart deploy/devbox`. Work in progress
  on the volume survives; push branches rather than leave work there.

## Guardrails and alerts

Tetragon (`kubernetes/infra/controllers/tetragon`) watches the box through the
`devbox-guardrails` TracingPolicyNamespaced (`kubernetes/apps/devbox/tracing-policy.yaml`).
It is **log-only**: nothing is blocked or killed. It reports when the box:

- reads a credential it should not have: `~/.kube/config`, a production kubeconfig, a
  talosconfig or a ServiceAccount token (the development kubeconfig is not watched);
- runs a tool for leaving the container or changing the kernel (`nsenter`, `unshare`,
  `mount`, `insmod`, `sudo` and similar);
- tries to become root (`setuid(0)`, `setgid(0)`), or attaches to a process (`ptrace`).

Tetragon exports only the dev box's events, plus every command it runs, to Loki. Other
namespaces are not exported.

| Where | What |
|-------|------|
| Grafana dashboard **Dev Box** (folder `kubernetes`) | Up or down, restarts, memory and CPU, guardrail events by hook, the events themselves and the commands run |
| Alert **Dev Box Guardrail Event** | Any guardrail event. Read the event on the dashboard: the binary, its arguments and the file |
| Alert **Dev Box Unavailable** | No available pod for 15 minutes |
| Alert **Dev Box Restarting** | More than 3 restarts in an hour, usually an expired Claude sign-in |

The alerts go to Discord like the others. To find events by hand:

```logql
{namespace="kube-system", container="export-stdout"} |= "process_kprobe" |= "devbox-guardrails"
```

To stop the box at once: `kubectl -n devbox scale deploy/devbox --replicas=0` (Flux puts it
back on its next reconcile unless `app-devbox` is suspended:
`flux suspend kustomization app-devbox`).

## Check it

```sh
export KUBECONFIG=~/.kube/homelab-production.config
kubectl -n flux-system get kustomization app-devbox
kubectl -n devbox get onepassworditem,pvc,pods
kubectl -n devbox logs deploy/devbox --tail=50
```

A pod that keeps restarting with Remote Control errors usually means the Claude
sign-in expired: exec in, run `claude auth login`, and it recovers on the next start.
A command that hangs on a connection is a host missing from `devbox-egress`; add it
deliberately.
