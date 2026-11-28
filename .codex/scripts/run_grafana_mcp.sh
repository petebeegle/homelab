#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd -- "$script_dir/../.." && pwd)"

GRAFANA_URL="${GRAFANA_URL:-https://monitoring.lab.petebeegle.com}"

if [[ -z "${GRAFANA_SERVICE_ACCOUNT_TOKEN:-}" ]]; then
  # The token is an output of terraform/external/grafana, whose state is in the S3 bucket.
  # shellcheck source=tools/terraform/state_keys.sh
  . "$repo_root/tools/terraform/state_keys.sh"
  if ! load_state_keys; then
    printf 'ERROR: cannot read the Grafana MCP token without the S3 state keys.\n' >&2
    exit 1
  fi
  if ! GRAFANA_SERVICE_ACCOUNT_TOKEN="$(terraform -chdir="$repo_root/terraform/external/grafana" output -raw mcp_token 2>/dev/null)" \
    || [[ -z "$GRAFANA_SERVICE_ACCOUNT_TOKEN" ]]; then
    printf 'ERROR: no mcp_token output in terraform/external/grafana (docs/runbooks/terraform-state.md).\n' >&2
    printf 'Apply that root, or set GRAFANA_SERVICE_ACCOUNT_TOKEN in the process environment.\n' >&2
    exit 1
  fi
fi

export GRAFANA_URL GRAFANA_SERVICE_ACCOUNT_TOKEN
exec uvx mcp-grafana "$@"
