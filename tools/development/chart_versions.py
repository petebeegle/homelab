#!/usr/bin/env python3
"""Is every chart version a PR newly pins in the development cluster published?

Deploying a version that isn't there can only fail, after holding the development
cluster for the whole readiness timeout (#690). This asks the chart's repository first.

Renders every development Flux Kustomization in two checkouts, as affected_dev.py does,
and looks up the HelmRelease charts that only the PR's has. PR content is only rendered
as data, never executed.

Only a repository that answers "not found" makes a chart missing. One that can't be
reached, a version Flux substitutes, or a source that isn't a HelmRepository says nothing
about the chart, so those are left for the deploy to judge.

Usage: chart_versions.py --base <main checkout> --head <PR checkout>
Prints why the PR can't be deployed, or nothing.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable, NamedTuple, Sequence

from affected_dev import documents, flux_kustomizations, render

LOOKUP_TIMEOUT_S = 30


class Chart(NamedTuple):
    name: str
    version: str
    repository: str


def field(doc: str, indent: int, key: str) -> str:
    """The value of `key` at `indent` spaces. kustomize's output is regular enough for this."""
    match = re.search(rf"(?m)^ {{{indent}}}{key}: (\S+)$", doc)
    return match.group(1).strip("\"'") if match else ""


def charts(root: Path) -> set[Chart]:
    """Every chart the development cluster's HelmReleases pin in this checkout."""
    docs = [doc for _, path in flux_kustomizations(root).values() for doc in documents(render(root / path))]
    repositories = {
        (field(doc, 2, "namespace"), field(doc, 2, "name")): field(doc, 2, "url")
        for doc in docs
        if re.search(r"(?m)^kind: HelmRepository$", doc)
    }
    found: set[Chart] = set()
    for doc in docs:
        spec = re.search(r"(?m)^  chart:\n    spec:\n((?:      .*\n?)+)", doc)
        if not re.search(r"(?m)^kind: HelmRelease$", doc) or not spec:
            continue
        pin = spec.group(1)
        source = (field(pin, 8, "namespace") or field(doc, 2, "namespace"), field(pin, 8, "name"))
        chart = Chart(field(pin, 6, "chart"), field(pin, 6, "version"), repositories.get(source, ""))
        if all(chart) and "${" not in "".join(chart):
            found.add(chart)
    return found


def new_charts(base: Path, head: Path) -> list[Chart]:
    return sorted(charts(head) - charts(base))


def missing(wanted: Sequence[Chart], run: Callable = subprocess.run) -> str | None:
    reasons = []
    for chart in wanted:
        if chart.repository.startswith("oci://"):
            where = [f"{chart.repository.rstrip('/')}/{chart.name}"]
        else:
            where = [chart.name, f"--repo={chart.repository}"]
        args = ["helm", "show", "chart", *where, f"--version={chart.version}"]
        try:
            proc = run(args, capture_output=True, text=True, timeout=LOOKUP_TIMEOUT_S)
            error = proc.stderr.strip() if proc.returncode else ""
        except subprocess.TimeoutExpired:
            error = f"no answer in {LOOKUP_TIMEOUT_S}s"
        if re.search(r"\bnot found\b", error):
            reasons.append(f"chart {chart.name} {chart.version} is not published in {chart.repository}")
        elif error:
            print(f"could not look up chart {chart.name} {chart.version}, so the deploy will tell: {error}", file=sys.stderr)
    return "; ".join(reasons) or None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--head", type=Path, required=True)
    args = parser.parse_args(argv)
    wanted = new_charts(args.base, args.head)
    for chart in wanted:
        print(f"new in development: {chart.name} {chart.version} from {chart.repository}", file=sys.stderr)
    reason = missing(wanted)
    if reason:
        print(reason)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
