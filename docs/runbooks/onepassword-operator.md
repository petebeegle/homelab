# Operate the 1Password Kubernetes Operator

The homelab uses the official Helm chart named `connect`, but 1Password Connect is disabled. Each cluster runs the first-party operator with direct service-account authentication and a cluster-isolated, read-only 1Password service account. Production checks for item changes every two hours. Development uses a one-year ticker as an effective manual-refresh mode because operator 1.12.0 cannot disable its `time.NewTicker` with zero.

## Credential boundaries

| Cluster | Readable vault | Bootstrap item reference |
| --- | --- | --- |
| development | `cluster development` | `op://cluster bootstrap/onepassword-development-operator/credential` |
| production | `cluster production` | `op://cluster bootstrap/onepassword-production-operator/credential` |

The `cluster bootstrap` vault is administrative storage for the service-account tokens. Operator service accounts must not be able to read it or the other cluster's vault. Do not export a service-account token, put it in `*.tfvars`, pass it as an argument, or print it. Terraform contains only the non-secret `op://` reference.

## Prepare production

Create a production service account with read-only access only to `cluster production`. Save its token in the `credential` field of `onepassword-production-operator` in `cluster bootstrap`. Create a disposable Login item named `k8s--onepassword-system--canary` in `cluster production`, with a non-empty built-in password field.

Sign in interactively and verify access without displaying values:

```bash
op read --no-newline \
  'op://cluster bootstrap/onepassword-production-operator/credential' \
  >/dev/null
op item get k8s--onepassword-system--canary \
  --vault 'cluster production' \
  --format=json >/dev/null
```

## Install the bootstrap Secret

The operator token is the one Secret a cluster needs before Flux can reconcile. Terraform installs it on apply; to install it on an existing cluster without Terraform:

```bash
KUBECONFIG=/home/vscode/.kube/homelab-production.config \
OP_SERVICE_ACCOUNT_TOKEN_REF='op://cluster bootstrap/onepassword-production-operator/credential' \
terraform/scripts/install-flux-bootstrap-secrets.sh
```

It never prints the token. Verify metadata only:

```bash
kubectl --kubeconfig /home/vscode/.kube/homelab-production.config \
  -n onepassword-system get secret onepassword-service-account-token -o name
```

## Verify reconciliation and rotation

After Flux applies the desired revision, verify the durable resources:

```bash
flux --kubeconfig /home/vscode/.kube/homelab-production.config \
  get kustomization onepassword-operator
kubectl --kubeconfig /home/vscode/.kube/homelab-production.config \
  -n onepassword-system get helmrelease onepassword-operator
kubectl --kubeconfig /home/vscode/.kube/homelab-production.config \
  -n onepassword-system rollout status deployment/onepassword-connect-operator \
  --timeout=10m
```

Run the disposable production canary:

```bash
python3 tools/development/verify_onepassword_operator.py \
  --vault 'cluster production' \
  --item k8s--onepassword-system--canary \
  --slug onepassword-prod-foundation \
  --kubeconfig /home/vscode/.kube/homelab-production.config \
  --timeout 10m
```

Success reports only the generated Secret resource-version transition, consuming pod UID transition, and namespace cleanup. Do not use `--keep` outside active debugging.

The verifier explicitly annotates its canary `OnePasswordItem` after editing the item, which triggers the watched resource to reconcile without waiting for periodic polling. To request the same item-scoped refresh during development diagnosis, update a non-secret annotation:

```bash
kubectl --kubeconfig /home/vscode/.kube/homelab-development.config \
  -n <namespace> annotate onepassworditem/<name> \
  homelab.petebeegle.com/refresh-request="$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  --overwrite
kubectl --kubeconfig /home/vscode/.kube/homelab-development.config \
  -n <namespace> wait onepassworditem/<name> \
  --for=condition=Ready=True --timeout=10m
```

Do not delete and recreate a `OnePasswordItem` to force refresh; deletion also deletes its owned Secret.

## Monitoring and diagnosis

Grafana alerts after ten minutes when the operator Deployment is absent/unavailable or a `OnePasswordItem` is not Ready. Production also runs `onepassword-ratelimit-probe`, a CronJob in `onepassword-system` that logs the operator token's rate limits every 15 minutes as `OP_RATELIMIT` lines (checking them costs no requests). Grafana warns when fewer than 250 account or token reads remain, when the operator logs `rate limit exceeded`, and when the probe has not reported for 45 minutes. To see the current headroom, read the newest `OP_RATELIMIT` lines in Loki (`{namespace="onepassword-system", app="onepassword-ratelimit-probe"}`). Start diagnosis with:

```bash
kubectl get onepassworditems.onepassword.com -A
kubectl -n onepassword-system get helmrelease,deployment,pods
kubectl -n onepassword-system logs deployment/onepassword-connect-operator --since=30m
```

A 1Password outage prevents refresh but does not remove an existing generated Secret. Confirm existing workloads remain running while investigating. Do not delete a durable `OnePasswordItem` as a diagnostic step: deletion also deletes its generated Kubernetes Secret.

If items stay not Ready with `failed to GetItemsByTitle using 1Password SDK: wasm error: out of bounds memory access` after 1Password is reachable again, the operator's SDK is stuck, and the operator will not recover by itself. Restart it:

```bash
kubectl -n onepassword-system rollout restart deployment/onepassword-connect-operator
kubectl -n onepassword-system rollout status deployment/onepassword-connect-operator --timeout=5m
```

This happened in development on 2026-12-10, after `my.1password.com` answered with an ISP certificate. Production's operator crash-looped through the same outage and recovered once 1Password was reachable. Development's kept running and failed every lookup for a week. Nobody noticed until a Flux health check on a `OnePasswordItem` blocked `cert-manager` and everything that depends on it.

If many or all items fail together, inspect service-account rate limits before changing item IDs or rotating tokens. Resolve the production token through the authenticated bootstrap reference and inject it only into the subprocess. The command needs the service account's name (`k9s-production-operator`; development's is `k8s-development-operator`):

```bash
OP_SERVICE_ACCOUNT_TOKEN='op://cluster bootstrap/onepassword-production-operator/credential' \
  op run -- op service-account ratelimit 'k9s-production-operator'
```

The `account` read/write row is shared across service accounts. This account currently permits 1000 requests/day. Production polls each item every two hours, so its 22 items use about 264 reads/day (hourly polling used about 528). The rest is headroom: an operator restart reads every item, and failing items are retried, about 80 reads an hour while lookups were failing on 2026-12-18 and 19. Development periodic polling is effectively disabled and refreshes are requested explicitly. If the account row reaches zero remaining, existing generated Secrets stay available, but item readiness cannot recover until the provider-reported reset time. A new service-account token does not bypass an exhausted account-wide limit.

Automatic production rotation can take up to one hour. For a planned urgent rotation, annotate only the affected `OnePasswordItem` as shown above, using the production kubeconfig, and verify its Ready condition, generated Secret resource version, and consumer rollout without printing values.

## Deleting an item

Do not delete a durable `OnePasswordItem` to retry generation. The operator deletes the Secret of the same name with it, even one it took over rather than created.
