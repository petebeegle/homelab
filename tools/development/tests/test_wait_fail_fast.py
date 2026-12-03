"""Smoke waits fail early when a container is stuck, instead of waiting out the whole timeout."""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import devverify as verify  # noqa: E402
from devverify.config import Duration  # noqa: E402

TARGET = ["-n", "flux-system", "wait", "kustomization.kustomize.toolkit.fluxcd.io/branch-app-x", "--for=condition=Ready"]


def pod(name: str, reason: str | None = None, message: str = "back-off pulling image", init: bool = False) -> dict:
    state = {"waiting": {"reason": reason, "message": message}} if reason else {"running": {}}
    statuses = [{"name": "app", "state": state}]
    status = {"phase": "Pending" if reason else "Running"}
    status["initContainerStatuses" if init else "containerStatuses"] = statuses
    return {"metadata": {"name": name, "namespace": "app-x"}, "status": status}


class FakeCluster:
    """A `kubectl wait` that times out (advancing the clock by its --timeout) until `ready_after`
    seconds, and pods that are stuck while `stuck(now)` says so."""

    def __init__(self, *, ready_after: float = 10_000, stuck=lambda now: None, wait_error: bool = False) -> None:
        self.now = 0.0
        self.ready_after = ready_after
        self.stuck = stuck
        self.wait_error = wait_error
        self.waits: list[str] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def __call__(self, args, **_):
        command = " ".join(args)
        if " wait " in command:
            self.waits.append(command)
            if self.wait_error:
                return SimpleNamespace(returncode=1, stdout="")
            step = int(re.search(r"--timeout=(\d+)s", command).group(1))
            if self.now + step >= self.ready_after:
                self.now = max(self.now, self.ready_after)
                return SimpleNamespace(returncode=0, stdout="")
            self.now += step
            return SimpleNamespace(returncode=1, stdout="")
        if command.endswith("get pods -o json"):
            reason = self.stuck(self.now)
            items = [pod("app-x-1"), *([pod("app-x-2", reason)] if reason else [])]
            return SimpleNamespace(returncode=0, stdout=json.dumps({"items": items}))
        return SimpleNamespace(returncode=0, stdout="")


def config():
    return SimpleNamespace(kubeconfig=Path("/kc"), timeout=Duration("10m", 600))


class WaitFailFastTest(unittest.TestCase):
    def wait(self, cluster: FakeCluster) -> None:
        verify.wait_failing_fast(config(), TARGET, namespace="app-x", runner=cluster, context="branch app-x",
                                 clock=cluster.clock, sleep=cluster.sleep)

    def test_a_ready_target_returns_after_one_wait(self) -> None:
        cluster = FakeCluster(ready_after=5)
        self.wait(cluster)
        self.assertEqual(len(cluster.waits), 1)

    def test_a_container_stuck_in_image_pull_backoff_fails_within_two_minutes(self) -> None:
        cluster = FakeCluster(stuck=lambda now: "ImagePullBackOff")
        with self.assertRaises(verify.VerificationError) as caught:
            self.wait(cluster)
        message = str(caught.exception)
        self.assertIn("app-x-2", message)
        self.assertIn("ImagePullBackOff", message)
        self.assertIn("back-off pulling image", message)
        self.assertLessEqual(cluster.now, 120, "must not wait out the 10-minute timeout")

    def test_a_pull_that_alternates_between_err_and_backoff_is_one_stuck_container(self) -> None:
        # A failing pull flips between ErrImagePull and ImagePullBackOff on every retry.
        cluster = FakeCluster(stuck=lambda now: "ErrImagePull" if int(now / 30) % 2 else "ImagePullBackOff")
        with self.assertRaises(verify.VerificationError):
            self.wait(cluster)
        self.assertLessEqual(cluster.now, 120)

    def test_every_stuck_reason_fails_early(self) -> None:
        for reason in ("ErrImagePull", "CrashLoopBackOff", "CreateContainerConfigError", "CreateContainerError", "InvalidImageName"):
            with self.subTest(reason=reason):
                cluster = FakeCluster(stuck=lambda now, r=reason: r)
                with self.assertRaisesRegex(verify.VerificationError, reason):
                    self.wait(cluster)
                self.assertLessEqual(cluster.now, 120)

    def test_a_stuck_init_container_fails_early(self) -> None:
        cluster = FakeCluster()
        original = cluster.__call__

        def call(args, **kw):
            if " ".join(args).endswith("get pods -o json"):
                return SimpleNamespace(returncode=0, stdout=json.dumps({"items": [pod("app-x-1", "CrashLoopBackOff", init=True)]}))
            return original(args, **kw)

        with self.assertRaisesRegex(verify.VerificationError, "CrashLoopBackOff"):
            verify.wait_failing_fast(config(), TARGET, namespace="app-x", runner=call, context="branch app-x",
                                     clock=cluster.clock, sleep=cluster.sleep)

    def test_a_briefly_stuck_container_is_waited_for(self) -> None:
        # One image pull retry or a single restart is not a failure.
        cluster = FakeCluster(ready_after=100, stuck=lambda now: "ErrImagePull" if now < 60 else None)
        self.wait(cluster)

    def test_without_stuck_containers_it_waits_the_whole_timeout(self) -> None:
        cluster = FakeCluster()
        with self.assertRaisesRegex(verify.VerificationError, "kustomization.kustomize.toolkit.fluxcd.io/branch-app-x"):
            self.wait(cluster)
        self.assertGreaterEqual(cluster.now, 600)
        self.assertLess(cluster.now, 640)

    def test_a_wait_that_errors_at_once_fails_at_once(self) -> None:
        # Not a timeout (the object does not exist, say): fail as kubectl wait always did.
        cluster = FakeCluster(wait_error=True)
        with self.assertRaises(verify.VerificationError):
            self.wait(cluster)
        self.assertEqual(len(cluster.waits), 1)

    def test_a_start_command_runs_first_then_the_wait(self) -> None:
        # `flux reconcile` requests the reconcile and waits; later slices only wait for Ready.
        cluster = FakeCluster(ready_after=45)
        start = ["flux", "--kubeconfig", "/kc", "reconcile", "kustomization", "branch-app-x", "--with-source"]
        original = cluster.__call__
        seen = []

        def call(args, **kw):
            seen.append(" ".join(args))
            if args[0] == "flux":
                step = int(re.search(r"--timeout=(\d+)s", " ".join(args)).group(1))
                cluster.now += step
                return SimpleNamespace(returncode=1, stdout="")
            return original(args, **kw)

        verify.wait_failing_fast(config(), TARGET, namespace="app-x", runner=call, context="branch app-x",
                                 start=start, clock=cluster.clock, sleep=cluster.sleep)
        flux_calls = [c for c in seen if c.startswith("flux ")]
        self.assertEqual(len(flux_calls), 1)
        self.assertIn("--timeout=30s", flux_calls[0])
        self.assertTrue(any(" wait kustomization" in c for c in seen[seen.index(flux_calls[0]):]))

    def test_the_app_reconcile_does_not_block_for_the_whole_timeout(self) -> None:
        # The activation's `flux reconcile kustomization` waits for health checks; with a stuck pod
        # that took the full 10 minutes before the checks below it could fail fast.
        source = (Path(__file__).resolve().parents[1] / "devverify" / "flux.py").read_text(encoding="utf-8")
        body = source.split("def reconcile_flux(", 1)[1].split("\ndef ", 1)[0]
        self.assertIn("wait_failing_fast(", body)
        self.assertNotRegex(body, r'"kustomization",\s*config\.kustomization,[^)]*config\.timeout\.raw')


if __name__ == "__main__":
    unittest.main()
