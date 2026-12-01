# Add Secret

Use this runbook to give a workload a credential, API key or other sensitive
value. Values live in 1Password. The 1Password operator writes them into the
cluster as a Kubernetes Secret named `<name>-onepassword`. The repo holds only
an ID-only `OnePasswordItem`, never the values.

## Critical Constraint

Never commit a Kubernetes `Secret` manifest that carries values, encrypted or
not. `tools/policy/check_secret_manifests.py` fails pre-commit, CI and the
agents' secret guard on one. The only Secret the repo may hold is an empty
`kubernetes.io/service-account-token` Secret, which Kubernetes fills in (see
`kubernetes/apps/dev-runner/token.yaml`).

Do not paste a value into chat, a shell argument, Git, a log or a PR.

## Procedure (production)

1. **Create the item.** In 1Password vault `cluster production`, create a Secure
   Note titled `k8s--<namespace>--<name>`. Leave the body empty. Add one custom
   field per Secret key, labelled with the exact key name. Add no URL, file or
   other populated field.
2. **Add it to the inventory.** Append an entry to
   `tools/onepassword/production_items.json`:

   ```json
   {"namespace": "<namespace>", "legacy_name": "<name>", "generated_name": "<name>-onepassword",
    "item_title": "k8s--<namespace>--<name>", "type": "Opaque", "keys": ["<key>", "..."]}
   ```

   `keys` is sorted. `type` is `Opaque` or `kubernetes.io/basic-auth`. Set
   `expected_count` at the top of the file to the new number of items; the
   default is 17.
3. **Render the manifest** from a signed-in user session. The service account
   cannot list vaults:

   ```bash
   unset OP_SERVICE_ACCOUNT_TOKEN
   python3 tools/onepassword/render_production_items.py --vault 'cluster production' --check-only
   python3 tools/onepassword/render_production_items.py --vault 'cluster production'
   ```

   The first run checks the item's fields without printing them. The second
   writes `kubernetes/clusters/production/onepassword-items/<namespace>--<name>-onepassword.yaml`
   and its `kustomization.yaml` entry. Check that the new `itemPath` holds only
   vault and item IDs.
4. **Reference `<name>-onepassword`** from the workload or HelmRelease, as below.
5. **After merge,** confirm the item is Ready and the workload reads the
   Secret. Don't print the values:

   ```bash
   kubectl -n <namespace> get onepassworditem <name>-onepassword
   kubectl -n <namespace> get secret <name>-onepassword -o jsonpath='{.data}' | jq 'keys'
   ```

The operator checks production items hourly. To pick up an edited value
sooner, see the refresh request in [1Password operator](./onepassword-operator.md).

## Development

Development has its own vault and holds none of production's values. An app
that runs in a development branch environment either gets its own development
item (`tools/onepassword/development_items.json` and
`render_development_items.py`, with the same `<name>-onepassword` name), or a
non-secret placeholder in its branch overlay. Jellyfin and Home Assistant use
placeholders; Immich has development items.

## HelmRelease References

Use the chart's supported mechanism. Common patterns:

```yaml
values:
  existingSecret: <name>-onepassword
```

or environment injection:

```yaml
values:
  envFrom:
    - secretRef:
        name: <name>-onepassword
```
