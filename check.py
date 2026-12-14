#!/usr/bin/env python3
"""Merge guard: the server-side copy of the local agent commit rules, run on pull requests into develop.

Every commit in the pull request (merges excluded) must:
  - carry a Co-Authored-By trailer naming a versioned model, or a `Human-Authored: yes` line;
  - if it is a fix, name an issue (#N) whose body or a comment has an Attribution section.
At least one commit in the pull request must carry a recorded external code review
(a note under refs/notes/external-review, written by record-external-review).

Exempt: pull requests opened by Dependabot; fixup!/squash!/amend! commits; commits that touch only .planning/.

Usage: check.py <base-sha> <head-sha>   (run in a checkout with full history; GH_TOKEN and GITHUB_REPOSITORY set)
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from typing import Any

NOTES_REF = "refs/notes/external-review"
MODEL_TRAILER = re.compile(
    r"^\s*Co-Authored-By:[^<\n]*\d[^<\n]*<", re.IGNORECASE | re.MULTILINE
)
HUMAN_AUTHORED = re.compile(
    r"^\s*Human-Authored:\s*yes\s*$", re.IGNORECASE | re.MULTILINE
)
FIX_SUBJECT = re.compile(r"^fix(?:\([^)\s]*\))?!?:\s")
EXEMPT_SUBJECT = re.compile(r"^(?:fixup|squash|amend)! ")
ISSUE_REF = re.compile(r"(?<![\w/])#([0-9]+)\b")
ATTRIBUTION = re.compile(
    r"^\s*(?:#{1,6}\s*|\*\*)attribution\b", re.IGNORECASE | re.MULTILINE
)
BOOKKEEPING_PREFIX = ".planning/"
BOT_AUTHORS = {"dependabot[bot]"}

IssueLookup = Callable[[str], "str | None"]


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], capture_output=True, text=True, check=True
    ).stdout


def pr_commits(base: str, head: str) -> list[str]:
    return git("rev-list", "--no-merges", "--reverse", f"{base}..{head}").split()


def only_bookkeeping(sha: str) -> bool:
    files = git(
        "diff-tree", "--no-commit-id", "--name-only", "-r", "--root", sha
    ).split()
    return bool(files) and all(f.startswith(BOOKKEEPING_PREFIX) for f in files)


def has_review_note(sha: str) -> bool:
    found = subprocess.run(
        ["git", "notes", f"--ref={NOTES_REF}", "show", sha],
        capture_output=True,
        text=True,
        check=False,
    )
    return found.returncode == 0 and "external-code-review:" in found.stdout


def commit_problems(sha: str, message: str, lookup: IssueLookup) -> list[str]:
    subject = message.splitlines()[0] if message else ""
    short = f"{sha[:12]} {subject!r}"
    problems = []
    if EXEMPT_SUBJECT.match(subject) or only_bookkeeping(sha):
        return problems
    if not (MODEL_TRAILER.search(message) or HUMAN_AUTHORED.search(message)):
        problems.append(
            f"{short}: no Co-Authored-By trailer naming a versioned model, and no 'Human-Authored: yes' line"
        )
    if FIX_SUBJECT.match(subject):
        numbers = ISSUE_REF.findall(message)
        if not numbers:
            problems.append(f"{short}: a fix that names no issue (#N)")
        for number in numbers:
            body = lookup(number)
            if body is None:
                problems.append(f"{short}: issue #{number} could not be read")
            elif not ATTRIBUTION.search(body):
                problems.append(f"{short}: issue #{number} has no Attribution section")
    return problems


def github_issue_text(number: str) -> str | None:
    """The issue's body, or failing an Attribution section there, the section from a comment.

    The local commit-msg guard accepts the section in the body or any comment. Each text is matched on its own,
    so a heading cannot be assembled across two of them, and comments are fetched only when the body lacks one.
    """
    repo = os.environ["GITHUB_REPOSITORY"]
    body = gh_json(f"repos/{repo}/issues/{number}")
    if body is None:
        return None
    text = body.get("body") or ""
    if ATTRIBUTION.search(text):
        return text
    comments = gh_json(f"repos/{repo}/issues/{number}/comments?per_page=100")
    if comments is None:
        return None
    found = [
        c.get("body") or "" for c in comments if ATTRIBUTION.search(c.get("body") or "")
    ]
    return found[0] if found else text


def gh_json(path: str) -> Any:
    got = subprocess.run(
        ["gh", "api", path], capture_output=True, text=True, check=False
    )
    if got.returncode != 0:
        return None
    return json.loads(got.stdout)


def same_tree(base: str, head: str) -> bool:
    return (
        git("rev-parse", f"{base}^{{tree}}").strip()
        == git("rev-parse", f"{head}^{{tree}}").strip()
    )


def run(base: str, head: str, pr_author: str, lookup: IssueLookup) -> list[str]:
    if pr_author in BOT_AUTHORS:
        return []
    if same_tree(base, head):
        # A pull request that leaves the base tree byte-identical (the content-preserving
        # main -> develop sync after a release) brings in no code to review.
        return []
    commits = pr_commits(base, head)
    if not commits:
        return []
    problems = []
    for sha in commits:
        problems.extend(
            commit_problems(sha, git("log", "-1", "--format=%B", sha), lookup)
        )
    if not any(has_review_note(sha) for sha in commits):
        problems.append(
            "no commit in this pull request carries a recorded external code review "
            f"({NOTES_REF}); run record-external-review and push the notes ref"
        )
    return problems


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    problems = run(argv[1], argv[2], os.environ.get("PR_AUTHOR", ""), github_issue_text)
    for problem in problems:
        print(f"::error::{problem}")
    if problems:
        print(f"merge-guard: {len(problems)} problem(s)", file=sys.stderr)
        return 1
    print("merge-guard: every commit passes")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
