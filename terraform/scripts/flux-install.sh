#!/bin/bash
set -euo pipefail

: "${FLUX_BOOTSTRAP_PATH:?FLUX_BOOTSTRAP_PATH is required}"
: "${GITHUB_USER:?GITHUB_USER is required}"

flux_branch="${FLUX_BOOTSTRAP_BRANCH:-main}"
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

# On a cluster that already runs Flux, `flux bootstrap` installs the CLI's own Flux version
# and commits gotk-components.yaml straight to $flux_branch. Flux upgrades go through the
# Renovate fluxcd PR and the development test instead (docs/runbooks/renovate.md), so refuse
# a CLI that does not match the cluster.
client_version="$(flux version --client -o yaml | sed -n 's/^flux: *//p')"
cluster_version="$(kubectl -n flux-system get deployment source-controller \
	-o jsonpath='{.metadata.labels.app\.kubernetes\.io/version}' 2>/dev/null || true)"
if [[ -n "$cluster_version" && "$cluster_version" != "$client_version" ]]; then
	echo "flux CLI is $client_version but the cluster runs Flux $cluster_version." >&2
	echo "Install flux CLI $cluster_version before re-running the bootstrap; nothing was changed." >&2
	exit 1
fi

"$script_dir/install-flux-bootstrap-secrets.sh"

# Retry bootstrap up to 3 times to handle CRD registration races on fresh clusters.
for i in 1 2 3; do
	flux bootstrap github \
		--owner="$GITHUB_USER" \
		--repository=homelab \
		--branch="$flux_branch" \
		--path="$FLUX_BOOTSTRAP_PATH" \
		--personal && break
	echo "flux bootstrap attempt $i failed, retrying in 15s..."
	sleep 15
done
