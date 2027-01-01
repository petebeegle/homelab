# orthanc

orthanc runs Claude Code agents from a GitHub Projects board. Its code, chart
and design live in [petebeegle-lab/orthanc](https://github.com/petebeegle-lab/orthanc).

| Cluster | Board | Repository |
|---------|-------|------------|
| production | `petebeegle-lab` #1 | `petebeegle-lab/orthanc` |
| development | `petebeegle-lab` #2 | `petebeegle-lab/orthanc-sandbox` |

Secrets: `orthanc-github-app-onepassword` (key `private-key`, the GitHub App's
PEM) and `orthanc-claude-token-onepassword` (key `token`, from
`claude setup-token`).

**Known exception.** Development's two items hold the same App key and Claude
token as production's. The secret rule is that development holds none of
production's values (`docs/runbooks/add-secret.md`). The fix is a second
GitHub App installed only on `orthanc-sandbox`, and a second Claude token.

**No smoke profile.** orthanc has no HTTP surface. It is proven in development
by taking a sandbox issue from Ready to a merged pull request.

## Releasing a version

Development runs a version first, and production follows once it is proven there.

1. **Read what changed for homelab.** Compare the two release tags in the orthanc
   repository. `charts/orthanc/values.yaml` shows settings to add or change here.
   `docs/metrics.md` shows metrics and outcomes: an outcome that is new goes into the
   panels of `orthanc-dashboard.json` (in
   `kubernetes/infra/monitoring/grafana/dashboards/`) and into `OUTCOMES` in
   `tools/tests/test_orthanc_dashboard.py`. Read the changelog for the rest.

   ```sh
   git diff orthanc-v<old> orthanc-v<new> -- charts/orthanc/values.yaml docs/metrics.md
   ```

2. **Development PR.** Add this to the HelmRelease patch in
   `development/kustomization.yaml`. Before the release is out, open the PR as a
   draft: its chart doesn't exist yet, so `dev-smoke` can't pass. Mark it ready once
   `helm show chart oci://ghcr.io/petebeegle-lab/charts/orthanc --version <new>`
   finds the chart.

   ```yaml
      - op: replace
        path: /spec/chart/spec/version
        value: <new>
   ```

3. **Prove it in development** after the merge: the controller logs `acting as`,
   `starting` and `polled`, a sandbox card goes from Ready to a merged pull request,
   and each new behaviour in the release is seen working. List these checks in the
   development PR.
4. **Production PR.** In one change, set the version in `base/app.yaml`, set the same
   version in the URL in
   `kubernetes/infra/monitoring/grafana/dashboards/orthanc-live-dashboard.yaml` (a
   test holds the two together), and remove development's override. Say in the PR
   what step 3 showed. To roll back, revert it.
