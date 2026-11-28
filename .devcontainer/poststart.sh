#!/usr/bin/env bash
set -euo pipefail

alias_file="${HOME}/.aliases.zsh"
kube_alias_source='[ -f /workspaces/homelab/scripts/kube-aliases.sh ] && . /workspaces/homelab/scripts/kube-aliases.sh'

mkdir -p "$(dirname "$alias_file")"
touch "$alias_file"
if ! grep -Fxq "$kube_alias_source" "$alias_file"; then
  printf '%s\n' "$kube_alias_source" >> "$alias_file"
fi

# Operator files (kubeconfig, talosconfig) from Terraform state in the S3 bucket.
# This needs the S3 keys, which a fresh container start usually lacks; the script
# then leaves the existing files alone. Run it by hand after `op signin`.
if ! tools/terraform/operator_files.sh; then
  echo "WARNING: operator files not refreshed; run tools/terraform/operator_files.sh once op is signed in"
fi

# Codex sandbox prerequisite. This should already be present from the
# devcontainer image build, but keep a clear warning if the container was not
# rebuilt after the Dockerfile change.
if ! command -v bwrap >/dev/null 2>&1; then
  echo "WARNING: bubblewrap is missing — rebuild the devcontainer so Codex sandboxing can use bwrap"
fi

# Codex-native agent tooling. Keep installs idempotent so rebuilding the
# devcontainer is predictable and day-to-day starts stay fast.
if ! command -v codex >/dev/null 2>&1; then
  npm install -g @openai/codex
fi

if ! command -v agnix >/dev/null 2>&1 || ! agnix --version >/dev/null 2>&1; then
  npm install -g agnix || true
fi

# The npm package may ship a glibc-linked binary newer than the Ubuntu base
# image supports. Prefer the musl release binary if the npm binary cannot run.
if ! agnix --version >/dev/null 2>&1; then
  mkdir -p "$HOME/.local/bin"
  tmpdir="$(mktemp -d)"
  curl -fsSL \
    "https://github.com/agent-sh/agnix/releases/download/v0.25.0/agnix-x86_64-unknown-linux-musl.tar.gz" \
    -o "$tmpdir/agnix.tar.gz"
  tar -xzf "$tmpdir/agnix.tar.gz" -C "$tmpdir"
  install -m 0755 "$tmpdir/agnix" "$HOME/.local/bin/agnix"
  rm -rf "$tmpdir"
fi
