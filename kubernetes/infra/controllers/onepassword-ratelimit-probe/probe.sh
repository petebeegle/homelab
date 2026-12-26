#!/usr/bin/env bash
# Logs one OP_RATELIMIT line per 1Password rate limit of the token in the environment,
# for Grafana's alerts (kubernetes/infra/monitoring/grafana/alerting/alert-rules-onepassword.yaml).
# Checking the limits costs no requests. A failed or unreadable check logs status=failed and exits 1.
set -uo pipefail

fail() {
  printf 'OP_RATELIMIT status=failed error="%s"\n' "$(printf '%s' "$1" | tr '\n"' "  " | cut -c1-200)"
  exit 1
}

table=$(op service-account ratelimit 2>&1) || fail "$table"

# TYPE ACTION LIMIT USED REMAINING RESET, where RESET may be several words ("23 hours from now").
rows=$(printf '%s\n' "$table" | awk '
  NR > 1 && NF >= 6 && $3 ~ /^[0-9]+$/ && $4 ~ /^[0-9]+$/ && $5 ~ /^[0-9]+$/ {
    reset = $6
    for (i = 7; i <= NF; i++) reset = reset " " $i
    printf "OP_RATELIMIT status=ok type=%s action=%s limit=%s used=%s remaining=%s reset=\"%s\"\n", $1, $2, $3, $4, $5, reset
  }')
[ -n "$rows" ] || fail "unreadable ratelimit output: $table"
printf '%s\n' "$rows"
