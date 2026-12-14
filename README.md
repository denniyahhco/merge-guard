# merge-guard

The organization-required check on pull requests into `develop` in every denniyahhco repository. It is the
server-side copy of the local agent commit rules:

- every commit names its model in a versioned `Co-Authored-By` trailer, or carries `Human-Authored: yes`
  (the local commit-msg hook refuses that line in agent sessions);
- every fix names an issue whose body or a comment has an Attribution section;
- at least one commit carries a recorded external code review (`record-external-review` writes and pushes
  `refs/notes/external-review`).

Dependabot pull requests, `fixup!`/`squash!`/`amend!` commits, `.planning/`-only commits and a pull request
whose head tree equals its base tree (the content-preserving `main` -> `develop` sync after a release) are exempt.

The workflow runs inside other repositories, where this private repository cannot be checked out, so
`build.py` embeds `check.py` in `.github/workflows/merge-guard.yml`. After changing `check.py`:

    python3 build.py && uv run --no-project --with pytest python -m pytest -q tests
