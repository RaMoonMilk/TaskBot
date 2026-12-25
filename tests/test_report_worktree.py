import asyncio
import subprocess

import pytest

from tg_inbox.report_worktree import ReportWorktreeError, report_worktree


def git(path, *args):
    return subprocess.check_output(("git", "-C", str(path), *args), text=True).strip()


@pytest.fixture
def repository(tmp_path):
    remote = tmp_path / "remote"
    remote.mkdir()
    git(remote, "init", "--initial-branch=main")
    git(remote, "-c", "commit.gpgsign=false", "-c", "user.email=test@example.org",
        "-c", "user.name=Test", "commit", "--allow-empty", "-m", "Main")
    git(tmp_path, "clone", str(remote), "project")
    return tmp_path / "project", tmp_path / "workspace"


def test_creation_from_origin_and_retry(repository):
    root, workspace = repository
    base = git(root, "rev-parse", "origin/main")
    git(root, "update-ref", "-d", "refs/remotes/origin/main")
    result = asyncio.run(report_worktree(root, 66, workspace=workspace))
    path = workspace / "hub-66"
    assert str(path) == result
    assert git(path, "rev-parse", "HEAD") == base
    assert git(path, "symbolic-ref", "HEAD") == "refs/heads/task-66"
    (path / "ongoing").write_text("unsaved work")
    assert asyncio.run(report_worktree(root, 66, str(path), workspace=workspace)) == result
    assert asyncio.run(report_worktree(root, 66, workspace=workspace)) == result
    assert (path / "ongoing").read_text() == "unsaved work"


def test_existing_branch_and_foreign_path_stay_untouched(repository):
    root, workspace = repository
    git(root, "branch", "task-66")
    previous = git(root, "rev-parse", "task-66")
    with pytest.raises(ReportWorktreeError):
        asyncio.run(report_worktree(root, 66, workspace=workspace))
    assert git(root, "rev-parse", "task-66") == previous
    workspace.mkdir(exist_ok=True)
    path = workspace / "hub-67"
    git(workspace, "clone", str(root), str(path))
    git(path, "switch", "-c", "task-67")
    with pytest.raises(ReportWorktreeError, match="другой рабочей копией"):
        asyncio.run(report_worktree(root, 67, workspace=workspace))
    assert git(path, "symbolic-ref", "HEAD") == "refs/heads/task-67"


def test_wrong_branch_and_symlink_are_rejected(repository):
    root, workspace = repository
    workspace.mkdir()
    path = workspace / "hub-66"
    git(root, "worktree", "add", "-b", "other", str(path), "main")
    with pytest.raises(ReportWorktreeError, match="другой рабочей копией"):
        asyncio.run(report_worktree(root, 66, workspace=workspace))
    (workspace / "hub-67").symlink_to(path, target_is_directory=True)
    with pytest.raises(ReportWorktreeError, match="Неподходящий каталог"):
        asyncio.run(report_worktree(root, 67, workspace=workspace))
