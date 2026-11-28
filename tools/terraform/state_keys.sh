# Source this to put the S3 state keys in AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY.
# Keys already in the environment win; otherwise they are read from the 1Password
# item "Terraform state S3" in the "terraform" vault (docs/runbooks/terraform-state.md),
# which needs a signed-in `op` or OP_SERVICE_ACCOUNT_TOKEN. Returns 1 if neither works.
# Never prints the keys.
load_state_keys() {
  if [[ -n "${AWS_ACCESS_KEY_ID:-}" && -n "${AWS_SECRET_ACCESS_KEY:-}" ]]; then
    export AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY
    return 0
  fi
  local access secret
  access="$(op read 'op://terraform/Terraform state S3/username' 2>/dev/null)" || access=""
  secret="$(op read 'op://terraform/Terraform state S3/credential' 2>/dev/null)" || secret=""
  if [[ -z "$access" || -z "$secret" ]]; then
    echo "no S3 state keys: set AWS_ACCESS_KEY_ID/AWS_SECRET_ACCESS_KEY or sign in to op" >&2
    return 1
  fi
  export AWS_ACCESS_KEY_ID="$access" AWS_SECRET_ACCESS_KEY="$secret"
}
