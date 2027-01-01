# orthanc

orthanc runs Claude Code agents from a GitHub Projects board. Its code, chart
and design live in [petebeegle-lab/orthanc](https://github.com/petebeegle-lab/orthanc).

| Cluster | Board | Repository |
|---------|-------|------------|
| production | `petebeegle-lab` #1 | `petebeegle-lab/orthanc` |
| production | `petebeegle-lab` #3 | `petebeegle-lab/orthanc-docs` |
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
