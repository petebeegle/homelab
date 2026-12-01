#!/usr/bin/env bash
# Blocks the agent when any tracked or new, non-ignored YAML file holds a Kubernetes
# Secret with values. Secret values live in 1Password (docs/runbooks/add-secret.md).
set -euo pipefail

root="$(git rev-parse --show-toplevel)"
if ! python3 "$root/tools/policy/check_secret_manifests.py" --root "$root" --include-untracked; then
  printf 'Secret guard: keep the values in 1Password and reference the OnePasswordItem Secret instead.\n' >&2
  exit 2
fi
