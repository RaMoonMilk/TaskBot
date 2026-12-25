"""Git worktrees for automatic reports."""

import asyncio
import os
from pathlib import Path


class ReportWorktreeError(Exception):
    pass


async def _git(path: Path, *args: str, timeout: float = 10) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        "git", "-C", str(path), "-c", "core.hooksPath=/dev/null", *args,
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except (TimeoutError, asyncio.CancelledError):
        if proc.returncode is None:
            proc.kill()
        await proc.wait()
        raise
    return proc.returncode, os.fsdecode(stdout).rstrip("\n")


async def _value(path: Path, *args: str) -> str:
    code, value = await _git(path, *args)
    if code or not value:
        raise ReportWorktreeError("Не удалось проверить рабочую копию Git")
    return value


async def report_worktree(root: Path, task_id: int, saved: str = "", *, workspace: Path) -> str:
    """Reuse a verified worktree or create one on a new branch from origin/main."""
    branch = f"task-{task_id}"
    path = workspace.resolve() / f"hub-{task_id}"
    if saved and Path(saved) != path:
        raise ReportWorktreeError("Путь рабочей копии карточки отличается от ожидаемого")

    async def verify() -> str:
        if path.is_symlink() or not path.is_dir() or path.resolve() != path:
            raise ReportWorktreeError("Неподходящий каталог рабочей копии")
        revision = ("rev-parse", "--path-format=absolute", "--git-common-dir")
        common = Path(await _value(root, *revision)).resolve()
        actual = Path(await _value(path, *revision)).resolve()
        top = await _value(path, "rev-parse", "--show-toplevel")
        active = await _value(path, "symbolic-ref", "HEAD")
        if actual != common or Path(top) != path or active != f"refs/heads/{branch}":
            raise ReportWorktreeError("Каталог занят другой рабочей копией")
        return str(path)

    if path.exists() or path.is_symlink():
        return await verify()
    if saved:
        raise ReportWorktreeError("Сохранённая рабочая копия отсутствует")
    base = "refs/remotes/origin/main"
    code, _ = await _git(root, "fetch", "--no-tags", "origin", f"refs/heads/main:{base}", timeout=90)
    if code:
        raise ReportWorktreeError("Не удалось получить origin/main")
    commit = await _value(root, "rev-parse", "--verify", f"{base}^{{commit}}")
    path.parent.mkdir(parents=True, exist_ok=True)
    code, _ = await _git(root, "worktree", "add", "-b", branch, str(path), commit, timeout=90)
    if code and not path.exists():
        raise ReportWorktreeError("Не удалось создать копию. Проверь ветку задачи в Git")
    return await verify()
