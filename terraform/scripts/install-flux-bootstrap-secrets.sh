#!/usr/bin/env bash
# Installs the one Secret Flux needs before it can reconcile: the 1Password
# service-account token the operator uses. Every other Secret comes from
# 1Password through a OnePasswordItem.
set -euo pipefail

token_file=""

cleanup() {
	if [[ -n "$token_file" && -f "$token_file" ]]; then
		rm -f -- "$token_file"
	fi
}
trap cleanup EXIT

command -v kubectl >/dev/null 2>&1 || {
	echo "kubectl is required to install Flux bootstrap secrets" >&2
	exit 1
}
command -v op >/dev/null 2>&1 || {
	echo "1Password CLI is required to install Flux bootstrap secrets" >&2
	exit 1
}

: "${OP_SERVICE_ACCOUNT_TOKEN_REF:?OP_SERVICE_ACCOUNT_TOKEN_REF is required}"
if [[ "$OP_SERVICE_ACCOUNT_TOKEN_REF" != op://* ]]; then
	echo "OP_SERVICE_ACCOUNT_TOKEN_REF must be an op:// secret reference" >&2
	exit 1
fi

token_file="$(mktemp)"
chmod 600 "$token_file"
if ! op read --no-newline "$OP_SERVICE_ACCOUNT_TOKEN_REF" >"$token_file"; then
	echo "failed to read the 1Password service-account token" >&2
	exit 1
fi
if [[ ! -s "$token_file" ]]; then
	echo "1Password service-account token reference returned an empty value" >&2
	exit 1
fi

kubectl create namespace onepassword-system \
	--dry-run=client -o yaml | kubectl apply -f -
kubectl create secret generic onepassword-service-account-token \
	--namespace=onepassword-system \
	--from-file=token="$token_file" \
	--dry-run=client -o yaml | kubectl apply -f -

echo "Flux bootstrap secrets installed"
