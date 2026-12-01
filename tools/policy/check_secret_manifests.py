#!/usr/bin/env python3
"""Fail when a committed Kubernetes Secret manifest carries values.

Secret values live in 1Password and reach the clusters through OnePasswordItems
(docs/runbooks/add-secret.md). The only Secret this repo may commit is one that
holds nothing: a `kubernetes.io/service-account-token` Secret, which Kubernetes
fills in. Encrypted values count as values too. Errors name the file and the
Secret, never the values.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ALLOWED_EMPTY_TYPES = {"kubernetes.io/service-account-token"}
DOCUMENT_SPLIT = re.compile(r"(?m)^---[ \t]*$")


def top_level(document: str, key: str) -> str | None:
    match = re.search(rf"(?m)^{re.escape(key)}:[ \t]*(.*?)[ \t]*$", document)
    return None if match is None else match.group(1)


def check_text(path: Path, text: str) -> list[str]:
    errors: list[str] = []
    for document in DOCUMENT_SPLIT.split(text):
        if top_level(document, "kind") != "Secret":
            continue
        name_match = re.search(r"(?m)^  name:[ \t]*(\S+)", document)
        name = name_match.group(1) if name_match else "<unnamed>"
        has_values = any(top_level(document, key) is not None for key in ("data", "stringData", "sops"))
        secret_type = top_level(document, "type")
        if has_values or secret_type not in ALLOWED_EMPTY_TYPES:
            errors.append(
                f"{path}: Secret/{name} must not be committed; keep its values in 1Password and "
                "add a OnePasswordItem (docs/runbooks/add-secret.md)"
            )
    return errors


def tracked_manifests(root: Path, include_untracked: bool = False) -> list[Path]:
    # --others --exclude-standard adds new files that are not ignored, for the agent hooks.
    extra = ["--cached", "--others", "--exclude-standard"] if include_untracked else []
    result = subprocess.run(
        ["git", "ls-files", "-z", *extra, "--", "*.yaml", "*.yml"],
        cwd=root,
        capture_output=True,
        check=True,
    )
    return [Path(name) for name in result.stdout.decode("utf-8").split("\0") if name]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument(
        "--include-untracked", action="store_true", help="also check new files git does not ignore"
    )
    args = parser.parse_args()
    errors: list[str] = []
    for relative in tracked_manifests(args.root, args.include_untracked):
        path = args.root / relative
        if path.is_file():
            errors += check_text(relative, path.read_text(encoding="utf-8", errors="replace"))
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
