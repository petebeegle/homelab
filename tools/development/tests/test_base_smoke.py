"""base_smoke: apply a PR to the development cluster's own platform, check it, always restore."""
from __future__ import annotations

import json
import re
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import base_smoke  # noqa: E402

SHA = "0123456789abcdef0123456789abcdef01234567"
CHILDREN = """\
apiVersion: kustomize.toolkit.fluxcd.io/v1
kind: Kustomization
metadata:
  name: cilium
  namespace: flux-system
spec:
  path: ./kubernetes/infra/network/cilium
  sourceRef:
    kind: GitRepository
    name: flux-system
---
apiVersion: kustomize.toolkit.fluxcd.io/v1
kind: Kustomization
metadata:
  name: app-whoami
  namespace: flux-system
spec:
  path: ./kubernetes/apps/whoami
  sourceRef:
    kind: GitRepository
    name: flux-system
"""


def ks(name: str, *, ready: bool = True, source: str = "flux-system", revision: str = "main@sha1:aaaa",
       suspend: bool = False, generation: int = 2, observed: int | None = None) -> dict:
    return {
        "metadata": {"name": name, "generation": generation},
        "spec": {"sourceRef": {"kind": "GitRepository", "name": source}, "suspend": suspend},
        "status": {
            "observedGeneration": generation if observed is None else observed,
            "lastAppliedRevision": revision,
            "conditions": [{"type": "Ready", "status": "True" if ready else "False", "message": "m"}],
        },
    }


class FakeCluster:
    """Answers the commands base_smoke runs, and records them."""

    def __init__(self, *, test_ready: bool = True, canary_ok: bool = True, recovers: bool = True,
                 children: str = CHILDREN) -> None:
        self.children = children
        self.helmreleases: list[dict] = []
        self.fail: str | None = None
        self.deleted: set[str] = set()
        self.commands: list[str] = []
        self.inputs: list[str] = []
        self.phase = "before"
        self.test_ready = test_ready
        self.canary_ok = canary_ok
        self.recovers = recovers
        self.quiet = True

    def kustomizations(self) -> list[dict]:
        if self.phase == "before":
            return [ks("flux-system"), ks("cilium"), ks("app-whoami")]
        if self.phase == "testing":
            rev = f"base-pr-7@sha1:{SHA}"
            return [
                ks("flux-system"),
                ks("cilium", source="base-pr-7", revision=rev, ready=self.test_ready),
                ks("app-whoami", source="base-pr-7", revision=rev),
                ks("new-from-pr", source="base-pr-7", revision=rev),
            ]
        # restored: root re-applied main's children; the PR-only child still points at base-pr-7
        return [ks("flux-system"), ks("cilium", ready=self.recovers), ks("app-whoami"), ks("new-from-pr", source="base-pr-7")]

    def __call__(self, args, input=None, **_):
        line = " ".join(args)
        self.commands.append(line)
        if input:
            self.inputs.append(input)
        out, rc = "", 0
        if self.fail and self.fail in line:
            return SimpleNamespace(returncode=1, stdout="", stderr="injected failure")
        if "get kustomizations.kustomize.toolkit.fluxcd.io" in line:
            out = json.dumps({"items": [i for i in self.kustomizations() if i["metadata"]["name"] not in self.deleted]})
        elif "delete kustomization.kustomize.toolkit.fluxcd.io" in line:
            self.deleted.update(args[args.index("kustomization.kustomize.toolkit.fluxcd.io") + 1:])
        elif "get helmreleases.helm.toolkit.fluxcd.io" in line:
            out = json.dumps({"items": self.helmreleases})
        elif "get gitrepository.source.toolkit.fluxcd.io/flux-system" in line:
            out = json.dumps({"spec": {"url": "ssh://git@github.com/o/r", "secretRef": {"name": "flux-system"}, "ref": {"branch": "main"}}})
        elif line.startswith("kubectl kustomize"):
            out = self.children
        elif "apply --server-side" in line and input and "kind: Kustomization" in input:
            self.phase = "testing"
            names = re.findall(r"kind: Kustomization\nmetadata:\n  name: (\S+)", input)
            out = "".join(f"kustomization.kustomize.toolkit.fluxcd.io/{n}\n" for n in names)
        elif "resume kustomization flux-system" in line:
            self.phase = "restored"
        elif "verify_branch_deploy.py" in line:
            rc = 0 if self.canary_ok else 1
        return SimpleNamespace(returncode=rc, stdout=out, stderr="")


def config(head: Path) -> base_smoke.Config:
    return base_smoke.Config(
        kubeconfig=Path("/kc"), pr=7, sha=SHA, head_dir=head,
        base_dir=Path("."), ready_timeout_s=60, poll_s=1, canaries=("whoami",),
    )


class BaseSmokeTest(unittest.TestCase):
    def run_smoke(self, cluster: FakeCluster) -> int:
        head = Path(tempfile.mkdtemp())
        return base_smoke.run(config(head), runner=cluster, sleep=lambda _s: None, clock=iter(range(0, 10_000, 5)).__next__)

    def index(self, cluster: FakeCluster, needle: str) -> int:
        return next(i for i, c in enumerate(cluster.commands) if needle in c)

    def test_passes_and_restores(self) -> None:
        cluster = FakeCluster()
        self.assertEqual(self.run_smoke(cluster), 0)
        order = [
            "annotate kustomization flux-system homelab.dev/base-smoke=pr-7",
            "suspend kustomization flux-system",
            "verify_branch_deploy.py",
            "resume kustomization flux-system",
            "delete gitrepository.source.toolkit.fluxcd.io/base-pr-7",
        ]
        positions = [self.index(cluster, step) for step in order]
        self.assertEqual(positions, sorted(positions), cluster.commands)

    def test_source_is_flux_systems_repo_at_the_prs_merge_onto_main(self) -> None:
        cluster = FakeCluster()
        self.run_smoke(cluster)
        source = json.loads(next(i for i in cluster.inputs if '"GitRepository"' in i))
        self.assertEqual(source["metadata"]["name"], "base-pr-7")
        self.assertEqual(source["spec"]["url"], "ssh://git@github.com/o/r")
        self.assertEqual(source["spec"]["secretRef"], {"name": "flux-system"})
        # The PR as it would land: GitHub's test merge onto main, never the (possibly stale) head,
        # published by the workflow as a temporary branch (Flux cannot fetch refs/pull/*/merge).
        self.assertEqual(source["spec"]["ref"], {"branch": "base-smoke/pr-7"})
        self.assertEqual(source["spec"]["interval"], "60m", "must not refetch a moved merge ref mid-test")

    def test_only_child_kustomizations_are_repointed(self) -> None:
        cluster = FakeCluster()
        self.run_smoke(cluster)
        applied = next(i for i in cluster.inputs if "kind: Kustomization" in i)
        self.assertEqual(applied.count("name: base-pr-7"), 2)
        self.assertNotIn("name: flux-system\n  namespace", applied.replace("  namespace: flux-system", ""))
        self.assertTrue(any("kustomize" in c and "clusters/development/infra" in c for c in cluster.commands))
        self.assertTrue(any("kustomize" in c and "clusters/development/apps" in c for c in cluster.commands))

    def test_settling_requires_every_child_still_on_the_pr_source(self) -> None:
        # A restore running underneath (a cancelled job's always() step) leaves every child Ready
        # on main. That must not count as the PR having settled.
        cluster = FakeCluster()
        real = cluster.kustomizations
        cluster.kustomizations = lambda: (  # type: ignore[method-assign]
            [ks("flux-system"), ks("cilium"), ks("app-whoami")] if cluster.phase == "testing" else real()
        )
        self.assertEqual(self.run_smoke(cluster), 1)
        self.assertFalse(any("verify_branch_deploy.py" in c for c in cluster.commands))

    def test_termination_signals_stop_the_process(self) -> None:
        import signal
        base_smoke.install_signal_handlers()
        handler = signal.getsignal(signal.SIGTERM)
        with self.assertRaises(SystemExit):
            handler(signal.SIGTERM, None)

    def test_kustomizations_only_the_pr_created_are_deleted_on_restore(self) -> None:
        cluster = FakeCluster()
        self.run_smoke(cluster)
        self.assertTrue(any("delete kustomization.kustomize.toolkit.fluxcd.io new-from-pr" in c for c in cluster.commands))
        self.assertFalse(any("delete kustomization.kustomize.toolkit.fluxcd.io cilium" in c for c in cluster.commands))

    def test_a_platform_that_never_settles_fails_but_still_restores(self) -> None:
        cluster = FakeCluster(test_ready=False)
        self.assertEqual(self.run_smoke(cluster), 1)
        self.assertFalse(any("verify_branch_deploy.py" in c for c in cluster.commands), "no canary on a broken base")
        self.assertTrue(any("resume kustomization flux-system" in c for c in cluster.commands))

    def test_canaries_deploy_known_good_apps_from_main(self) -> None:
        cluster = FakeCluster()
        self.run_smoke(cluster)
        canary = next(c for c in cluster.commands if "verify_branch_deploy.py" in c)
        self.assertIn("--branch main", canary)

    def test_a_failed_canary_fails_but_still_restores(self) -> None:
        cluster = FakeCluster(canary_ok=False)
        self.assertEqual(self.run_smoke(cluster), 1)
        self.assertTrue(any("resume kustomization flux-system" in c for c in cluster.commands))
        self.assertTrue(any("cleanup_pr_envs.py" in c and "pr-7" in c for c in cluster.commands))

    def test_a_development_that_does_not_recover_is_its_own_failure(self) -> None:
        cluster = FakeCluster(recovers=False)
        self.assertEqual(self.run_smoke(cluster), 2)

    def test_branch_environments_are_not_part_of_the_platform(self) -> None:
        # An app smoke run or a hand run (`verify_branch_deploy.py --keep`) has its own
        # Kustomization on its own source in flux-system, and its HelmReleases. Neither is
        # something the root applies, so neither may block, fail or be deleted by the test.
        cluster = FakeCluster()
        real_ks = cluster.kustomizations
        branch_env = ks("branch-home-assistant-hatest", source="branch-home-assistant-hatest", ready=False)
        cluster.kustomizations = lambda: real_ks() + [branch_env]  # type: ignore[method-assign]
        original = cluster.__call__

        def call(args, input=None, **kw):
            if "get helmreleases.helm.toolkit.fluxcd.io" in " ".join(args):
                cluster.commands.append(" ".join(args))
                hr = {"metadata": {"name": "jellyfin-hatest", "namespace": "jellyfin-hatest",
                                   "labels": {"kustomize.toolkit.fluxcd.io/name": "branch-jellyfin-hatest"}},
                      "status": {"conditions": [{"type": "Ready", "status": "False", "message": "installing"}]}}
                return SimpleNamespace(returncode=0, stdout=json.dumps({"items": [hr]}), stderr="")
            return original(args, input=input, **kw)

        head = Path(tempfile.mkdtemp())
        code = base_smoke.run(config(head), runner=call, sleep=lambda _s: None, clock=iter(range(0, 10_000, 5)).__next__)
        self.assertEqual(code, 0, "\n".join(cluster.commands))
        self.assertFalse(any("delete kustomization.kustomize.toolkit.fluxcd.io branch-home-assistant-hatest" in c
                             for c in cluster.commands))

    def test_refuses_to_start_on_an_unhealthy_development(self) -> None:
        cluster = FakeCluster()
        cluster.kustomizations = lambda: [ks("flux-system"), ks("cilium", ready=False)]  # type: ignore[method-assign]
        self.assertEqual(self.run_smoke(cluster), 1)
        self.assertFalse(any("suspend" in c for c in cluster.commands), "must not touch an unhealthy development")

    def test_children_are_applied_as_the_roots_field_manager(self) -> None:
        # The root re-applies main's children as kustomize-controller. Only when the PR's spec was
        # applied by that same field manager does that apply remove what the PR added; a separate
        # manager would keep owning those fields after the restore.
        cluster = FakeCluster()
        self.run_smoke(cluster)
        applies = [c for c in cluster.commands if "apply --server-side" in c]
        child_apply = applies[1:]
        self.assertTrue(child_apply)
        for c in child_apply:
            self.assertIn("--field-manager=kustomize-controller", c)

    def test_stamp_stays_when_the_root_cannot_be_resumed(self) -> None:
        # The stale sweep finds a killed or failed restore by the stamp. Removing it first would
        # leave development suspended with nothing that ever resumes it.
        cluster = FakeCluster()
        cluster.fail = "resume kustomization flux-system"
        self.assertEqual(self.run_smoke(cluster), 2)
        self.assertFalse(any("homelab.dev/base-smoke-" in c for c in cluster.commands), cluster.commands)

    def test_stamp_is_removed_only_once_development_is_restored(self) -> None:
        cluster = FakeCluster()
        self.assertEqual(self.run_smoke(cluster), 0)
        removed = self.index(cluster, "homelab.dev/base-smoke-")
        self.assertGreater(removed, self.index(cluster, "delete gitrepository.source.toolkit.fluxcd.io/base-pr-7"))
        last_poll = max(i for i, c in enumerate(cluster.commands) if "get kustomizations" in c)
        self.assertGreater(removed, last_poll)

    def test_restore_waits_until_children_have_processed_mains_spec(self) -> None:
        # Right after the root re-applies main, each child's Ready condition is still the one it
        # reported for the PR. It only means "restored" once the child has seen the new spec.
        cluster = FakeCluster()
        real = cluster.kustomizations
        cluster.kustomizations = lambda: (  # type: ignore[method-assign]
            [ks("flux-system"), ks("cilium", generation=3, observed=2), ks("app-whoami")]
            if cluster.phase == "restored" else real()
        )
        self.assertEqual(self.run_smoke(cluster), 2)

    def test_restore_waits_until_no_child_is_on_the_prs_revision(self) -> None:
        cluster = FakeCluster()
        real = cluster.kustomizations
        cluster.kustomizations = lambda: (  # type: ignore[method-assign]
            [ks("flux-system"), ks("cilium", revision=f"base-smoke/pr-7@sha1:{SHA}"), ks("app-whoami")]
            if cluster.phase == "restored" else real()
        )
        self.assertEqual(self.run_smoke(cluster), 2)

    def test_refuses_to_start_when_development_is_suspended(self) -> None:
        # A person suspended the root or a child on purpose; the test's restore would resume it.
        for suspended in ("flux-system", "cilium"):
            with self.subTest(suspended=suspended):
                cluster = FakeCluster()
                cluster.kustomizations = lambda s=suspended: [  # type: ignore[method-assign]
                    ks("flux-system", suspend=s == "flux-system"), ks("cilium", suspend=s == "cilium")]
                self.assertEqual(self.run_smoke(cluster), 1)
                self.assertFalse(any("suspend kustomization" in c or "resume" in c for c in cluster.commands))
                self.assertFalse(any("get kustomizations" in c for c in cluster.commands[2:]), "fails at once, no wait")

    def test_refuses_to_start_when_a_helmrelease_is_not_ready(self) -> None:
        # Otherwise a HelmRelease that was already broken is blamed on the PR.
        cluster = FakeCluster()
        cluster.helmreleases = [{"metadata": {"name": "jellyfin", "namespace": "jellyfin"},
                                 "status": {"conditions": [{"type": "Ready", "status": "False", "message": "x"}]}}]
        self.assertEqual(self.run_smoke(cluster), 1)
        self.assertFalse(any("suspend kustomization" in c for c in cluster.commands))

    def test_a_pr_that_removes_a_development_kustomization_can_pass(self) -> None:
        # The removed child is left on main during the test (the root prunes it once the PR
        # merges), so it is not on the PR's source; that is not development changing underneath.
        only_cilium = CHILDREN.split("---\n")[0]
        cluster = FakeCluster(children=only_cilium)
        real = cluster.kustomizations
        rev = f"base-pr-7@sha1:{SHA}"
        cluster.kustomizations = lambda: (  # type: ignore[method-assign]
            [ks("flux-system"), ks("cilium", source="base-pr-7", revision=rev), ks("app-whoami")]
            if cluster.phase == "testing" else real()
        )
        self.assertEqual(self.run_smoke(cluster), 0, "\n".join(cluster.commands))


class RecoverStaleTest(unittest.TestCase):
    """The sweep's safety net: a job killed mid-test leaves the root suspended and stamped."""

    def cluster_with_root(self, annotations: dict, suspended: bool = True) -> FakeCluster:
        cluster = FakeCluster()
        cluster.phase = "testing"
        original = cluster.__call__

        def call(args, input=None, **kw):
            line = " ".join(args)
            if "get kustomization.kustomize.toolkit.fluxcd.io/flux-system" in line:
                cluster.commands.append(line)
                root = {"metadata": {"name": "flux-system", "annotations": annotations}, "spec": {"suspend": suspended}}
                return SimpleNamespace(returncode=0, stdout=json.dumps(root), stderr="")
            return original(args, input=input, **kw)

        cluster.call = call  # type: ignore[attr-defined]
        return cluster

    def recover(self, cluster: FakeCluster, now: float) -> int:
        return base_smoke.recover_stale(
            Path("/kc"), max_age_s=3600, runner=cluster.call, now=now, sleep=lambda _s: None,
            clock=iter(range(0, 10_000, 5)).__next__,
        )

    def test_restores_a_root_stamped_more_than_an_hour_ago(self) -> None:
        cluster = self.cluster_with_root({"homelab.dev/base-smoke": "pr-7", "homelab.dev/suspended-at": "1000"})
        self.assertEqual(self.recover(cluster, now=1000 + 3601), 0)
        self.assertTrue(any("resume kustomization flux-system" in c for c in cluster.commands))
        self.assertTrue(any("delete gitrepository.source.toolkit.fluxcd.io/base-pr-7" in c for c in cluster.commands))

    def test_an_unreachable_cluster_is_a_clean_failure(self) -> None:
        def broken(args, input=None, **_):
            return SimpleNamespace(returncode=1, stdout="", stderr="error loading config file")
        code = base_smoke.recover_stale(Path("/kc"), max_age_s=0, runner=broken, now=0, sleep=lambda _s: None,
                                        clock=iter(range(0, 100, 5)).__next__)
        self.assertEqual(code, 2)

    def test_restores_a_stamped_root_that_was_resumed_but_not_restored(self) -> None:
        # The restore resumed the root and then failed (development did not settle in time). The
        # stamp is still there, so the sweep tries again.
        cluster = self.cluster_with_root({"homelab.dev/base-smoke": "pr-7", "homelab.dev/suspended-at": "1000"},
                                         suspended=False)
        self.assertEqual(self.recover(cluster, now=1000 + 3601), 0)
        self.assertTrue(any("delete gitrepository.source.toolkit.fluxcd.io/base-pr-7" in c for c in cluster.commands))
        self.assertTrue(any("homelab.dev/base-smoke-" in c for c in cluster.commands))

    def test_leaves_a_running_test_alone(self) -> None:
        cluster = self.cluster_with_root({"homelab.dev/base-smoke": "pr-7", "homelab.dev/suspended-at": "1000"})
        self.assertEqual(self.recover(cluster, now=1000 + 600), 0)
        self.assertFalse(any("resume" in c for c in cluster.commands))

    def test_leaves_a_root_a_person_suspended_alone(self) -> None:
        cluster = self.cluster_with_root({})
        self.assertEqual(self.recover(cluster, now=10_000_000), 0)
        self.assertFalse(any("resume" in c for c in cluster.commands))


if __name__ == "__main__":
    unittest.main()


class HeadDirMustBeTheMergeTest(unittest.TestCase):
    """--head-dir is what the test applies to development, so it must be the PR merged onto
    main (--sha), not the PR head: a PR branch behind main would bring back whatever main has
    since removed (it once resurrected a deleted SOPS decryption secret and stalled every child)."""

    def git(self, *args: str, cwd: Path) -> str:
        import subprocess

        return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()

    def checkout(self, root: Path) -> str:
        root.mkdir()
        self.git("init", "-q", cwd=root)
        (root / "f").write_text("x", encoding="utf-8")
        self.git("add", "f", cwd=root)
        self.git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "c", cwd=root)
        return self.git("rev-parse", "HEAD", cwd=root)

    def test_refuses_a_head_dir_not_at_the_merge_sha(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            head = Path(tmp) / "pr"
            self.checkout(head)
            ran = []
            original = base_smoke.run
            base_smoke.run = lambda config: ran.append(config) or 0
            try:
                with self.assertRaises(SystemExit) as stop:
                    base_smoke.main(["--kubeconfig", "k", "--pr", "1", "--sha", "0" * 40, "--head-dir", str(head)])
            finally:
                base_smoke.run = original
            self.assertNotEqual(stop.exception.code, 0)
            self.assertEqual(ran, [], "it must stop before touching development")

    def test_accepts_a_head_dir_at_the_merge_sha(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            head = Path(tmp) / "pr"
            sha = self.checkout(head)
            ran = []
            original = base_smoke.run
            base_smoke.run = lambda config: ran.append(config) or 0
            try:
                code = base_smoke.main(["--kubeconfig", "k", "--pr", "1", "--sha", sha, "--head-dir", str(head)])
            finally:
                base_smoke.run = original
            self.assertEqual(code, 0)
            self.assertEqual(len(ran), 1)
