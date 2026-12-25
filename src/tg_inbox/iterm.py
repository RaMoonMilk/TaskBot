"""Вкладки Codex в iTerm2. AppleScript получает только аргументы, без кода из задачи."""
import asyncio
import json
import logging
import os
import secrets
import shlex
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from . import iterm_graphite, sessions
from .instance import SUFFIX, codex_options

SCRIPT = r"""
on run argv
    set op to item 1 of argv
    set target to item 2 of argv
    set terminalProfile to item 3 of argv
    set missingProfileError to "No profile exists named '" & terminalProfile & "'"
    if application "iTerm2" is not running and op is not "open" then return ""
    tell application "iTerm2"
        set resultText to ""
        set panelWindow to missing value
        repeat with w in windows
            repeat with t in tabs of w
                repeat with s in sessions of t
                    set sessionKey to id of s
                    if op is "list" then
                        set resultText to resultText & sessionKey & linefeed
                    else if op is "prompt" and sessionKey is target then
                        set device to tty of s
                        set expected to item 6 of argv
                        set checkCmd to "/bin/ps -ww -t " & quoted form of device & " -o stat=,pid=,ucomm=,args= | /usr/bin/awk -v token=" & quoted form of expected & " '$1 ~ /[+]/ && $3 == \"codex\" {for (i=4;i<=NF;i++) if ($i==token) print $2}'"
                        set targetPid to do shell script checkCmd
                        if targetPid is not "" and targetPid does not contain linefeed then
                            tell s to write text terminalProfile without newline
                            delay 0.4
                            if (id of s is not target) or (tty of s is not device) then return ""
                            if (do shell script checkCmd) is not targetPid then return ""
                            tell s to write text (ASCII character 13) without newline
                            return sessionKey
                        end if
                        return ""
                    else if op is "focus" and sessionKey is target then
                        select w
                        select t
                        select s
                        activate
                        return sessionKey
                    else if op is "open" and (profile name of s is item 4 of argv or (item 5 of argv is "shared" and (profile name of s is "Taskbot" or profile name of s is "TaskBot Panel"))) then
                        if panelWindow is missing value or id of w is id of current window then set panelWindow to window id (id of w)
                    end if
                end repeat
            end repeat
        end repeat
        if op is not "open" then return resultText
        if panelWindow is missing value and item 5 of argv is "shared" then set panelWindow to current window
        if panelWindow is missing value then
            if terminalProfile is not "" then
                try
                    set panelWindow to (create window with profile terminalProfile command target)
                on error errText number errNum
                    if errNum is not 1 or errText is not missingProfileError then error errText number errNum
                    set panelWindow to (create window with default profile command target)
                end try
            else
                set panelWindow to (create window with default profile command target)
            end if
            set newSession to current session of panelWindow
        else
            if terminalProfile is not "" then
                try
                    tell panelWindow to set newTab to (create tab with profile terminalProfile command target)
                on error errText number errNum
                    if errNum is not 1 or errText is not missingProfileError then error errText number errNum
                    tell panelWindow to set newTab to (create tab with default profile command target)
                end try
            else
                tell panelWindow to set newTab to (create tab with default profile command target)
            end if
            set newSession to current session of newTab
        end if
        select panelWindow
        select newSession
        activate
        return id of newSession
    end tell
end run
"""


async def control(op, value="", profile="", expected=""):
    proc = await asyncio.create_subprocess_exec(
        "/usr/bin/osascript", "-e", SCRIPT, op, value, profile, "TaskBot Panel " + os.getenv("WEB_PORT", "8765") + SUFFIX, "separate" if SUFFIX else "shared", expected,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), 15)
    except (TimeoutError, asyncio.CancelledError):
        if proc.returncode is None:
            proc.kill()
        await proc.wait()
        raise
    if proc.returncode:
        raise RuntimeError(err.decode(errors="replace").strip()[:350])
    return out.decode().strip()


def find_thread(marker, cwd):
    """Не используем --last: несколько задач могут стартовать в одной папке."""
    index = sessions.CODEX_HOME / "state_5.sqlite"
    if not index.is_file():
        return None
    with closing(sqlite3.connect(index.as_uri() + "?mode=ro", uri=True, timeout=.3)) as conn:
        rows = conn.execute("SELECT id FROM threads WHERE cwd=? AND instr(first_user_message, ?) > 0 "
                            "AND archived=0 LIMIT 2", (cwd, marker)).fetchall()
    if len(rows) == 1 and sessions.SESSION_RE.fullmatch(rows[0][0]):
        return rows[0][0]
    return None


def key(task):
    return f"iterm.task.{task['id']}"


def binding(db, task):
    entry = json.loads(db.get_setting(key(task)) or "{}")
    if entry.get("project") != task["project"] or entry.get("worktree") != task["worktree"]:
        return {}
    if entry.get("sid") and task["session_id"] != entry.get("task_sid", entry["sid"]):
        return {}
    if entry.get("marker"):
        try:
            sid = find_thread(entry["marker"], entry["cwd"])
        except sqlite3.Error:
            logging.exception("Индекс сессий Codex временно недоступен")
            return entry
        if sid:
            entry["launch_marker"] = entry.pop("marker")
            entry["sid"] = sid
            if task["session_id"] == entry.get("task_sid"):
                db.set_session(task["id"], sid)
                entry["task_sid"] = sid
            db.set_setting(key(task), json.dumps(entry))
    return entry


async def send_prompt(entry, prompt):
    expected = entry.get("launch_marker") or entry["sid"]
    if any(c in prompt for c in ("\n", "\r", "\x1b")):
        return False
    sid = entry["sid"]
    before = await asyncio.to_thread(sessions.prompt_position, sid, prompt)
    if await control("prompt", entry["tab"], prompt, expected) != entry["tab"]:
        return False
    if before is not None:
        for _ in range(20):
            await asyncio.sleep(.2)
            after = await asyncio.to_thread(sessions.prompt_position, sid, prompt)
            if after is not None and after > before:
                return True
    raise TimeoutError("Codex не подтвердил запрос")


async def snapshot(db):
    if not db.conn.execute("SELECT 1 FROM settings WHERE key LIKE 'iterm.task.%' LIMIT 1").fetchone():
        return set()
    try:
        return set((await control("list")).splitlines())
    except (OSError, RuntimeError, TimeoutError):
        return None


def state(db, task, tabs):
    entry = binding(db, task)
    sid = entry.get("sid") or task["session_id"]
    if not entry and not sid:
        return None
    alive = tabs is not None and entry.get("tab") in tabs
    return {"alive": alive if tabs is not None else None, "title": task["title"], "session": bool(sid),
            "activity": "working" if alive and sid and sessions.active_turn(sid) else "idle"}


def local_path(task):
    project = task["project"]
    if not project or project in (".", "..") or "/" in project:
        return None
    if root := os.getenv("TASKBOT_WORKSPACE"):
        path = Path(root).expanduser() / project
        if path.is_dir() and (not task["worktree"] or str(path) == task["worktree"]):
            return path.resolve()
    return None


async def launch(db, task, cwd, binary, prompt, sid, model, effort):
    entry = {"project": task["project"], "worktree": task["worktree"], "cwd": str(cwd), "sid": sid,
             "task_sid": task["session_id"]}
    args = [binary, *codex_options()]
    if sid:
        if not sessions.codex_thread(sid):
            raise ValueError("Сессия Codex не найдена. Проверь ID в карточке задачи.")
        index = sessions.CODEX_HOME / "state_5.sqlite"
        if index.is_file():
            with closing(sqlite3.connect(index.as_uri() + "?mode=ro", uri=True, timeout=.3)) as conn:
                row = conn.execute("SELECT cwd FROM threads WHERE id=?", (sid,)).fetchone()
            if row and Path(row[0]).resolve() != cwd.resolve():
                raise ValueError("Сессия Codex относится к другой папке. Проверь рабочую копию и ID сессии.")
        args.append("resume")
    args.extend(["--model", model, "-c", f'model_reasoning_effort="{effort}"'])
    if sid:
        args.append(sid)
        if prompt:
            args.append(prompt)
    else:
        entry["marker"] = "TaskBot-" + secrets.token_hex(16)
        args.append(f"{prompt}\n\nID запуска: {entry['marker']}")
    title = f"TaskBot #{task['id']}"
    # Команда iTerm2 разбирается отдельно от shell. Текст задания в AppleScript не попадает.
    with tempfile.NamedTemporaryFile(mode="w", prefix="taskbot-codex-", dir="/tmp", delete=False) as f:
        f.write('set -e\n/bin/rm -f -- "$0"\n')
        f.write(f"cd -- {shlex.quote(str(cwd))}\n")
        f.write(f"printf '\\033]1;{title}\\007'\n")
        f.write("export PATH=/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH\n")
        f.write("unset TELEGRAM_BOT_TOKEN OWNER_USER_ID BOT_USERNAME\n")
        f.write("export PATH=" + shlex.quote(str(Path(__file__).resolve().parents[2] / "bin")) + ":$PATH\n")
        f.write("exec " + shlex.join(args) + "\n")
    try:
        profile = await iterm_graphite.launch_profile(db)
        entry["tab"] = await control("open", "/bin/zsh -f " + f.name, profile)
        if not entry["tab"]:
            raise RuntimeError("iTerm2 не вернул ID вкладки")
    except BaseException:
        Path(f.name).unlink(missing_ok=True)
        raise
    db.set_setting(key(task), json.dumps(entry))
    return "resumed" if sid else "started"
