"""Command-line entry point for development branch verification."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from .config import DEFAULT_KUBECONFIG, DEFAULT_TIMEOUT, VerificationError, config_from_args, parse_duration, validate_app, validate_branch, validate_slug
from .profiles import load_smoke_profile, render_profile_value, supported_apps
from .summary import step_summary_path
from .terraform import check_terraform_inputs
from .workflow import run_acceptance


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Verify an app branch environment on the homelab development cluster."
    )
    parser.add_argument("--app", required=True, type=validate_app, choices=sorted(supported_apps()))
    parser.add_argument("--branch", required=True, type=validate_branch)
    parser.add_argument("--slug", required=True, type=validate_slug)
    parser.add_argument("--push", action="store_true", help="Push current HEAD to origin as --branch before activation.")
    parser.add_argument("--terraform-apply", action="store_true", help="Run terraform apply after a successful plan.")
    parser.add_argument(
        "--include-cluster-base",
        action="store_true",
        help="Temporarily reconcile the development base from --branch before branch app verification.",
    )
    parser.add_argument(
        "--browser",
        action="store_true",
        help="After the cluster-side checks, load the route in a real browser (Playwright) before cleanup. Fails closed.",
    )
    parser.add_argument(
        "--ci",
        action="store_true",
        help="CI mode: check the development base is healthy first and skip the Terraform step (the CI runner has no tfvars or state).",
    )
    parser.add_argument("--kubeconfig", type=Path, default=DEFAULT_KUBECONFIG)
    parser.add_argument("--timeout", type=parse_duration, default=parse_duration(DEFAULT_TIMEOUT))
    parser.add_argument("--keep", action="store_true", help="Keep branch Flux resources for debugging.")
    parser.add_argument(
        "--print-route-urls",
        action="store_true",
        help="Print rendered profile route URLs for browser or Playwright smoke handoff, then exit.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    config = config_from_args(args)
    if args.print_route_urls:
        profile = load_smoke_profile(config.app)
        for route_url in profile.route_urls:
            print(render_profile_value(route_url, config=config, field="routeUrls"))
        return 0
    try:
        check_terraform_inputs(config)
        run_acceptance(config, step_summary=step_summary_path())
    except VerificationError as exc:
        print(f"verification failed: {exc}", file=sys.stderr)
        return 1
    return 0
