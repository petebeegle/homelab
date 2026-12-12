#!/usr/bin/env bash
# Main process of the dev box pod (docs/runbooks/devbox.md).
#
# 1. Seed an empty home volume from the image, and point the repo's development kubeconfig path
#    at the mounted dev-runner kubeconfig.
# 2. Wait until the one-time setup is done (sign-ins, clone, first Remote Control run), which
#    the operator marks with ~/.devbox/ready. Until then the pod stays up for `kubectl exec`.
# 3. Run the Remote Control server in the workspace. If it exits (it gives up after about ten
#    minutes of refused connections), the container exits and Kubernetes restarts it.
set -euo pipefail

home="${HOME:-/home/vscode}"
workspace="${DEVBOX_WORKSPACE:-/workspaces/homelab}"
ready="${home}/.devbox/ready"
dev_kubeconfig="${DEV_CLUSTER_KUBECONFIG:-/var/run/dev-cluster/kubeconfig}"

# -n: never overwrite what is already on the volume.
if [ -d /opt/devbox/home-seed ]; then
  cp -an /opt/devbox/home-seed/. "${home}/" 2>/dev/null || true
fi

mkdir -p "${home}/.kube" "${home}/.devbox"
if [ -f "${dev_kubeconfig}" ]; then
  ln -sfn "${dev_kubeconfig}" "${home}/.kube/homelab-development.config"
fi

alias_line="[ -f ${workspace}/scripts/kube-aliases.sh ] && . ${workspace}/scripts/kube-aliases.sh"
for rc in "${home}/.bashrc" "${home}/.zshrc"; do
  touch "${rc}"
  grep -Fxq "${alias_line}" "${rc}" || printf '%s\n' "${alias_line}" >> "${rc}"
done

if [ ! -f "${ready}" ]; then
  cat <<EOF
dev box: one-time setup is not done yet. Open a shell with
  kubectl --kubeconfig ~/.kube/homelab-production.config -n devbox exec -it deploy/devbox -- bash
and follow docs/runbooks/devbox.md, then: touch ${ready}
EOF
  until [ -f "${ready}" ]; do sleep 10; done
fi

cd "${workspace}"
exec claude remote-control \
  --spawn worktree \
  --name "${DEVBOX_SESSION_NAME:-homelab devbox}" \
  --permission-mode "${DEVBOX_PERMISSION_MODE:-default}"
