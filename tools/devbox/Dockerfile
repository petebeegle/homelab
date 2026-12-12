# The dev box image: the repo's devcontainer (built by `devcontainer build` from the config that
# tools/devbox/render_devcontainer.py renders, docker-in-docker removed) plus what an always-on,
# unattended pod needs: Claude Code for Remote Control, Chromium for the browser smoke tests,
# tmux, and the entrypoint. Built by .github/workflows/devbox-image.yml on GitHub-hosted runners.
ARG BASE_IMAGE=homelab-devcontainer:ci
FROM ${BASE_IMAGE}

# Pinned. The image digest, not Claude Code's own updater, decides the version in the pod.
ARG CLAUDE_CODE_VERSION=2.1.341
# Must match tests/browser/package.json (tools/devbox/tests/test_devbox.py enforces it).
ARG PLAYWRIGHT_VERSION=1.56.1

USER root

ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

RUN apt-get update \
    && apt-get install -y --no-install-recommends tmux \
    && rm -rf /var/lib/apt/lists/*

RUN npm install -g "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" \
    && npx -y "playwright@${PLAYWRIGHT_VERSION}" install --with-deps chromium \
    && chmod -R a+rX /ms-playwright \
    && rm -rf /var/lib/apt/lists/* /root/.npm

# The pod mounts a volume over /home/vscode, which hides what the devcontainer features put
# there. Keep a copy for the entrypoint to seed an empty volume from.
RUN mkdir -p /opt/devbox \
    && cp -a /home/vscode /opt/devbox/home-seed

COPY entrypoint.sh /usr/local/bin/devbox-entrypoint
RUN chmod 0755 /usr/local/bin/devbox-entrypoint

ENV DISABLE_AUTOUPDATER=1

USER vscode
WORKDIR /workspaces
ENTRYPOINT ["/usr/local/bin/devbox-entrypoint"]
