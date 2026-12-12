#!/usr/bin/env python3
"""Render the dev box's devcontainer config from the repo's own .devcontainer/devcontainer.json.

The dev box image is the same devcontainer, built by `devcontainer build` on a GitHub-hosted
runner, so the two cannot drift. Two things change:

- docker-in-docker is dropped: it needs a privileged pod, and the dev box namespace enforces
  Pod Security `baseline`.
- the pre-commit feature is dropped: it installs the newest pipx, which refuses to use the
  shared /usr/local/py-utils it sets up. tools/devbox/Dockerfile installs a pinned pre-commit.
- lifecycle commands and forwarded ports are dropped: the pod runs tools/devbox/entrypoint.sh
  instead, and `devcontainer build` does not run them anyway.

The output is written next to the source so the config's relative paths (the Dockerfile) still
resolve. It is a build artifact and is not committed.

Usage: python3 tools/devbox/render_devcontainer.py [.devcontainer/devcontainer.json]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


OUTPUT_NAME = "devcontainer.devbox.json"
DROPPED_FEATURES = ("docker-in-docker", "features/pre-commit")
DROPPED_KEYS = ("postCreateCommand", "postStartCommand", "postAttachCommand", "forwardPorts")


def strip_jsonc(text: str) -> str:
    """Remove // and /* */ comments and trailing commas outside strings."""
    out: list[str] = []
    i, n = 0, len(text)
    in_string = False
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
        elif text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end == -1 else end
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            if end == -1:
                raise ValueError("unterminated block comment")
            i = end + 2
        elif ch == ",":
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j < n and text[j] in "]}":
                i += 1  # trailing comma
            else:
                out.append(ch)
                i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def loads_jsonc(text: str) -> dict:
    return json.loads(strip_jsonc(text))


def devbox_config(source: dict) -> dict:
    config = {key: value for key, value in source.items() if key not in DROPPED_KEYS}
    config["features"] = {
        ref: options
        for ref, options in source.get("features", {}).items()
        if not any(name in ref for name in DROPPED_FEATURES)
    }
    return config


def write(source: Path) -> Path:
    config = devbox_config(loads_jsonc(source.read_text(encoding="utf-8")))
    out = source.parent / OUTPUT_NAME
    out.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    return out


def main(argv: list[str]) -> int:
    source = Path(argv[1] if len(argv) > 1 else ".devcontainer/devcontainer.json")
    print(write(source))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
