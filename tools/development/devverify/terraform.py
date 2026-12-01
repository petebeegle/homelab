"""Terraform and Git helpers for branch deployment verification."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path

from .config import AppConfig, REPO_ROOT, Runner, VerificationError
from .kube import run_command


def push_branch(config: AppConfig, *, runner: Runner, repo_root: Path = REPO_ROOT) -> None:
    run_command(
        ["git", "push", "origin", f"HEAD:refs/heads/{config.branch}"],
        runner=runner,
        cwd=repo_root,
        timeout=config.timeout,
    )


def check_terraform_inputs(
    config: AppConfig, *, repo_root: Path = REPO_ROOT, environ: Mapping[str, str] = os.environ
) -> None:
    """Fail before any work when a local run cannot plan development.

    The development root keeps its state in the S3 bucket and its inputs in an ignored
    terraform.tfvars (docs/runbooks/terraform-state.md). CI runs skip Terraform.
    """
    if config.ci:
        return
    problems = []
    tfvars = repo_root / "terraform" / "development" / "terraform.tfvars"
    if not tfvars.is_file():
        problems.append(
            "terraform/development/terraform.tfvars is missing; in a worktree, copy it from the main "
            "checkout or run `tools/terraform/fetch_tfvars.sh development`"
        )
    missing = [key for key in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY") if not environ.get(key)]
    if missing:
        problems.append(
            f"{' and '.join(missing)} not set for the S3 state backend; run "
            "`. tools/terraform/state_keys.sh && load_state_keys` in this shell first"
        )
    if problems:
        raise VerificationError("cannot plan development: " + "; ".join(problems))


def run_terraform(config: AppConfig, *, runner: Runner, repo_root: Path = REPO_ROOT) -> None:
    terraform_dir = "terraform/development"
    terraform = "terraform"
    run_command(
        [terraform, f"-chdir={terraform_dir}", "init", "-input=false", "-no-color"],
        runner=runner,
        cwd=repo_root,
        timeout=config.timeout,
    )
    run_command(
        [terraform, f"-chdir={terraform_dir}", "validate", "-no-color"],
        runner=runner,
        cwd=repo_root,
        timeout=config.timeout,
    )
    run_command(
        [terraform, f"-chdir={terraform_dir}", "plan", "-detailed-exitcode", "-input=false", "-no-color"],
        runner=runner,
        cwd=repo_root,
        timeout=config.timeout,
        success_codes=(0, 2),
    )
    if config.terraform_apply:
        run_command(
            [terraform, f"-chdir={terraform_dir}", "apply", "-input=false", "-no-color", "-auto-approve"],
            runner=runner,
            cwd=repo_root,
            timeout=config.timeout,
        )
