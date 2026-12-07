#!/usr/bin/env python3
"""Write .github/workflows/merge-guard.yml with check.py embedded.

The workflow runs as an organization-required workflow in other repositories, where this private repository
cannot be checked out, so the check travels inside the workflow file. Run after every change to check.py.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent
WORKFLOW = ROOT / ".github/workflows/merge-guard.yml"
HEADER = """name: merge-guard
on:
  pull_request:
    types: [opened, synchronize, reopened, edited]
permissions:
  contents: read
  issues: read
  pull-requests: read
jobs:
  merge-guard:
    runs-on: ubuntu-latest
    timeout-minutes: 10
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - name: fetch review notes
        run: git fetch --no-tags origin '+refs/notes/external-review:refs/notes/external-review' || echo "no review notes on the remote"
      - name: check commits
        env:
          GH_TOKEN: ${{ github.token }}
          PR_AUTHOR: ${{ github.event.pull_request.user.login }}
        run: |
          cat > "$RUNNER_TEMP/check.py" <<'MERGE_GUARD_EOF'
"""
FOOTER = """          MERGE_GUARD_EOF
          python3 "$RUNNER_TEMP/check.py" "${{ github.event.pull_request.base.sha }}" "${{ github.event.pull_request.head.sha }}"
"""


def render() -> str:
    body = "".join(
        f"          {line}\n" if line else "\n"
        for line in (ROOT / "check.py").read_text().splitlines()
    )
    return HEADER + body + FOOTER


if __name__ == "__main__":
    WORKFLOW.write_text(render())
