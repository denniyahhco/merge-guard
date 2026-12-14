"""Tests for the merge guard, against real temporary git repositories."""

from __future__ import annotations

import importlib.util
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("check", ROOT / "check.py")
check = importlib.util.module_from_spec(spec)
assert spec.loader
spec.loader.exec_module(check)

TRAILER = "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
ATTRIBUTED = {"7": "Broken.\n\n## Attribution\n- Introduced: abc\n"}


def lookup(number: str) -> str | None:
    return ATTRIBUTED.get(number, "no section here" if number == "8" else None)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for key in list(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    git("init", "-q", "-b", "develop")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "T")
    git("config", "commit.gpgsign", "false")
    commit("README", "chore: base\n\n" + TRAILER)
    return tmp_path


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def commit(path: str, message: str) -> str:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(target.read_text() + "x\n" if target.exists() else "x\n")
    git("add", path)
    git("commit", "-q", "-m", message)
    return git("rev-parse", "HEAD")


def review(sha: str) -> None:
    git(
        "notes",
        "--ref=refs/notes/external-review",
        "add",
        "-m",
        "external-code-review: now\nlanes: agy\n",
        sha,
    )


def run(base: str, author: str = "agent") -> list[str]:
    return check.run(base, git("rev-parse", "HEAD"), author, lookup)


def test_reviewed_commit_with_trailer_passes(repo: Path) -> None:
    base = git("rev-parse", "HEAD")
    review(commit("a.txt", "feat: a\n\n" + TRAILER))
    assert run(base) == []


def test_commit_without_trailer_is_refused(repo: Path) -> None:
    base = git("rev-parse", "HEAD")
    review(commit("a.txt", "feat: a"))
    problems = run(base)
    assert len(problems) == 1
    assert "no Co-Authored-By trailer naming a versioned model" in problems[0]


def test_unversioned_trailer_is_refused(repo: Path) -> None:
    base = git("rev-parse", "HEAD")
    review(commit("a.txt", "feat: a\n\nCo-Authored-By: Claude <noreply@anthropic.com>"))
    assert "no Co-Authored-By trailer" in run(base)[0]


def test_human_authored_line_passes(repo: Path) -> None:
    base = git("rev-parse", "HEAD")
    review(commit("a.txt", "feat: a\n\nHuman-Authored: yes"))
    assert run(base) == []


def test_pull_request_without_review_note_is_refused(repo: Path) -> None:
    base = git("rev-parse", "HEAD")
    commit("a.txt", "feat: a\n\n" + TRAILER)
    problems = run(base)
    assert len(problems) == 1
    assert "carries a recorded external code review" in problems[0]


def test_review_note_on_a_commit_outside_the_pull_request_does_not_count(
    repo: Path,
) -> None:
    base = git("rev-parse", "HEAD")
    review(base)
    commit("a.txt", "feat: a\n\n" + TRAILER)
    assert "carries a recorded external code review" in run(base)[0]


def test_fix_naming_an_attributed_issue_passes(repo: Path) -> None:
    base = git("rev-parse", "HEAD")
    review(commit("a.txt", "fix: a (#7)\n\n" + TRAILER))
    assert run(base) == []


def test_fix_naming_no_issue_is_refused(repo: Path) -> None:
    base = git("rev-parse", "HEAD")
    review(commit("a.txt", "fix: a\n\n" + TRAILER))
    assert "a fix that names no issue" in run(base)[0]


def test_fix_naming_an_unattributed_issue_is_refused(repo: Path) -> None:
    base = git("rev-parse", "HEAD")
    review(commit("a.txt", "fix: a (#8)\n\n" + TRAILER))
    assert "issue #8 has no Attribution section" in run(base)[0]


def test_fix_naming_an_unreadable_issue_is_refused(repo: Path) -> None:
    base = git("rev-parse", "HEAD")
    review(commit("a.txt", "fix: a (#9)\n\n" + TRAILER))
    assert "issue #9 could not be read" in run(base)[0]


def test_planning_only_commit_needs_no_trailer(repo: Path) -> None:
    base = git("rev-parse", "HEAD")
    commit(".planning/STATE.md", "docs: state")
    review(commit("a.txt", "feat: a\n\n" + TRAILER))
    assert run(base) == []


def test_dependabot_pull_request_is_exempt(repo: Path) -> None:
    base = git("rev-parse", "HEAD")
    commit("a.txt", "chore(deps): bump x")
    assert run(base, author="dependabot[bot]") == []


def test_workflow_run_block_stays_inside_its_yaml_block() -> None:
    lines = (ROOT / ".github/workflows/merge-guard.yml").read_text().splitlines()
    start = next(
        i
        for i, line in enumerate(lines)
        if line.strip() == "run: |" and "check.py" in lines[i + 1]
    )
    outside = [
        line for line in lines[start + 1 :] if line and not line.startswith(" " * 10)
    ]
    assert outside == []


def test_workflow_embeds_the_current_check() -> None:
    build_spec = importlib.util.spec_from_file_location("build", ROOT / "build.py")
    build = importlib.util.module_from_spec(build_spec)
    assert build_spec.loader
    build_spec.loader.exec_module(build)
    assert (ROOT / ".github/workflows/merge-guard.yml").read_text() == build.render()


def fake_gh(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    body: str,
    comments: list[str],
    comments_fail: bool = False,
    fail: bool = False,
) -> None:
    import json as _json

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (tmp_path / "body.json").write_text(_json.dumps({"body": body}))
    (tmp_path / "comments.json").write_text(
        _json.dumps([{"body": c} for c in comments])
    )
    script = bin_dir / "gh"
    script.write_text(
        "#!/bin/sh\n"
        + ("exit 1\n" if fail else "")
        + 'case "$2" in */comments*) '
        + ("exit 1;;" if comments_fail else 'cat "$FAKE/comments.json";;')
        + ' *) cat "$FAKE/body.json";; esac\n'
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE", str(tmp_path))
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")


def guard(base: str) -> list[str]:
    return check.run(base, git("rev-parse", "HEAD"), "agent", check.github_issue_text)


def test_attribution_in_a_comment_counts(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_gh(
        repo, monkeypatch, "Broken.", ["Thanks.", "## Attribution\n- Introduced: abc\n"]
    )
    base = git("rev-parse", "HEAD")
    review(commit("a.txt", "fix: a (#7)\n\n" + TRAILER))
    assert guard(base) == []


def test_issue_with_no_attribution_anywhere_is_refused(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_gh(repo, monkeypatch, "Broken.", ["Thanks."])
    base = git("rev-parse", "HEAD")
    review(commit("a.txt", "fix: a (#7)\n\n" + TRAILER))
    assert "issue #7 has no Attribution section" in guard(base)[0]


def test_a_heading_split_across_body_and_comment_does_not_count(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_gh(repo, monkeypatch, "Broken.\n##", ["Attribution is pending."])
    base = git("rev-parse", "HEAD")
    review(commit("a.txt", "fix: a (#7)\n\n" + TRAILER))
    assert "issue #7 has no Attribution section" in guard(base)[0]


def test_an_attributed_body_passes_when_comments_cannot_be_read(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_gh(
        repo, monkeypatch, "## Attribution\n- Introduced: abc\n", [], comments_fail=True
    )
    base = git("rev-parse", "HEAD")
    review(commit("a.txt", "fix: a (#7)\n\n" + TRAILER))
    assert guard(base) == []


def test_issue_lookup_failure_is_unreadable(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_gh(repo, monkeypatch, "", [], fail=True)
    assert check.github_issue_text("7") is None


def sync_shaped(repo: Path, strategy: list[str]) -> str:
    """A release-style branch off base with an unreviewed, trailer-less commit, merged back."""
    base = git("rev-parse", "HEAD")
    git("switch", "-q", "-c", "main")
    commit("a.txt", "release: v9")
    git("switch", "-q", "develop")
    commit("b.txt", "feat: b\n\n" + TRAILER)
    tip = git("rev-parse", "HEAD")
    git("merge", "-q", "--no-edit", *strategy, "main")
    return tip


def test_pull_request_that_leaves_the_base_tree_unchanged_is_exempt(repo: Path) -> None:
    tip = sync_shaped(repo, ["-s", "ours"])
    assert run(tip) == []


def test_pull_request_that_changes_the_tree_is_still_checked(repo: Path) -> None:
    tip = sync_shaped(repo, [])
    problems = run(tip)
    assert any("no Co-Authored-By trailer" in p for p in problems), problems
    assert any("carries a recorded external code review" in p for p in problems), (
        problems
    )
