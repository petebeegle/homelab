#!/usr/bin/env bash
# Write each cluster's kubeconfig and talosconfig from its Terraform state in the S3 bucket:
#
#   ~/.kube/homelab-<cluster>.config and ~/.talos/homelab-<cluster>.config
#
# A file is replaced only by a non-empty output, so a missing key or output never
# empties a working config. Exits 1 if any file could not be written.
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# shellcheck source=tools/terraform/state_keys.sh
. "$repo/tools/terraform/state_keys.sh"
load_state_keys || { echo "operator files left unchanged" >&2; exit 1; }

failed=0
for cluster in development production; do
  for output in kubeconfig talosconfig; do
    case "$output" in
      kubeconfig) target="$HOME/.kube/homelab-$cluster.config" ;;
      talosconfig) target="$HOME/.talos/homelab-$cluster.config" ;;
    esac
    mkdir -p "$(dirname "$target")"
    tmp="$(mktemp "$target.tmp.XXXXXX")"
    if terraform -chdir="$repo/terraform/$cluster" output -raw "$output" > "$tmp" 2>/dev/null && [[ -s "$tmp" ]]; then
      chmod 600 "$tmp"
      mv "$tmp" "$target"
      echo "$cluster $output: written to $target"
    else
      rm -f "$tmp"
      echo "$cluster $output: unavailable; left $target unchanged" >&2
      failed=1
    fi
  done
done
exit "$failed"
