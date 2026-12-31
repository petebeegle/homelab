# The dev box image: the repo's devcontainer (built by `devcontainer build` from the config that
# tools/devbox/render_devcontainer.py renders, docker-in-docker and pre-commit removed) plus what an always-on,
# unattended pod needs: Claude Code for Remote Control, Chromium for the browser smoke tests,
# tmux, and the entrypoint. Built by .github/workflows/devbox-image.yml on GitHub-hosted runners.
ARG BASE_IMAGE=homelab-devcontainer:ci
# Must match tests/browser/package.json (tools/devbox/tests/test_devbox.py enforces it).
ARG PLAYWRIGHT_VERSION=1.56.1

# Chromium comes from the official Playwright image, as for the CI runner
# (tools/ci/runner-image), not from Playwright's CDN, whose download can stall a build.
FROM mcr.microsoft.com/playwright:v${PLAYWRIGHT_VERSION}-noble AS playwright
RUN rm -rf /ms-playwright/firefox-* /ms-playwright/webkit-*

FROM ${BASE_IMAGE}

# Pinned. The image digest, not Claude Code's own updater, decides the version in the pod.
ARG CLAUDE_CODE_VERSION=2.1.341
ARG PLAYWRIGHT_VERSION
# In place of the devcontainer's pre-commit feature, which render_devcontainer.py drops.
ARG PRE_COMMIT_VERSION=4.7.0

USER root

ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

RUN apt-get update \
    && apt-get install -y --no-install-recommends tmux \
    && rm -rf /var/lib/apt/lists/*

# uv comes from the devcontainer's astral.sh-uv feature.
RUN UV_TOOL_DIR=/opt/uv-tools UV_TOOL_BIN_DIR=/usr/local/bin UV_PYTHON_INSTALL_DIR=/opt/uv-python \
        uv tool install "pre-commit==${PRE_COMMIT_VERSION}" \
    && chmod -R a+rX /opt/uv-tools \
    && if [ -d /opt/uv-python ]; then chmod -R a+rX /opt/uv-python; fi

COPY --from=playwright /ms-playwright /ms-playwright

# Chromium's system libraries, from Ubuntu's archive.
RUN npm install -g "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" \
    && npx -y "playwright@${PLAYWRIGHT_VERSION}" install-deps chromium \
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
