import plistlib
import sys
from types import SimpleNamespace

import pytest
from dotenv import dotenv_values

from tg_inbox import setup


def test_port_collision(monkeypatch):
    monkeypatch.setattr(setup, "available", lambda port: port == 8767)
    assert setup.choose_port({}, False) == 8767
    assert setup.choose_port({}, True) == 8765
    with pytest.raises(SystemExit):
        setup.choose_port({"WEB_PORT": "8765"}, False)


def test_no_takeover(monkeypatch, tmp_path):
    monkeypatch.setattr(setup.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(setup, "loaded", lambda label: True)
    with pytest.raises(SystemExit):
        setup.own_service("local.taskbot.web")
    path = tmp_path / "Library/LaunchAgents/local.taskbot.web.plist"
    path.parent.mkdir(parents=True)
    path.write_bytes(plistlib.dumps({"Label": "local.taskbot.web", "WorkingDirectory": "/another"}))
    with pytest.raises(SystemExit):
        setup.own_service("local.taskbot.web")


@pytest.mark.parametrize(("options", "forwarded"), [
    ([], []),
    (["--keep-window-size"], ["--keep-window-size"]),
    (["--vertical-tabs"], ["--vertical-tabs"]),
    (["--keep-window-size", "--vertical-tabs"], ["--vertical-tabs"]),
])
def test_install_repeat_and_optional_steps(monkeypatch, tmp_path, options, forwarded):
    monkeypatch.setattr(setup.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(setup, "ROOT", tmp_path)
    monkeypatch.setattr(setup, "ENV", tmp_path / ".env")
    (tmp_path / ".env.example").write_text("SAMPLE=original\n")
    user_command = tmp_path / ".local/bin/taskbot"
    user_command.parent.mkdir(parents=True)
    user_command.write_text("mine")
    monkeypatch.setattr(setup, "own_service", lambda label: False)
    monkeypatch.setattr(setup.shutil, "which", lambda name: "codex")
    monkeypatch.setattr(setup, "available", lambda port: port != 8765)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "outside")
    calls = []
    monkeypatch.setattr(setup, "ready", lambda url: calls.append(url))
    monkeypatch.setattr(setup.time, "sleep", lambda _: None)

    def simulate(args, **kw):
        calls.append(tuple(args))
        return SimpleNamespace(returncode=0, stdout="state = running")

    monkeypatch.setattr(setup.subprocess, "run", simulate)
    monkeypatch.setattr(sys, "argv", ["install", "--no-open", "--model", "demo", "--effort", "medium"])
    setup.main()
    assert "TELEGRAM_BOT_TOKEN" not in setup.os.environ
    assert not any("tg_inbox.setup_telegram" in cmd for cmd in calls)
    assert "http://127.0.0.1:8766" in calls
    monkeypatch.setattr(sys, "argv", ["install", "--no-open", "--telegram", "--iterm", *options])
    setup.main()
    assert (sys.executable, "-m", "tg_inbox.setup_iterm", *forwarded) in calls
    assert calls.index((sys.executable, "-m", "tg_inbox.setup_telegram")) < calls.index((setup.CLI, "bot-on"))
    assert user_command.read_text() == "mine"
    assert setup.ENV.stat().st_mode & 0o777 == 0o600
    assert dotenv_values(setup.ENV) == {"SAMPLE":"original", "WEB_PORT":"8766",
                                       "TASKBOT_SESSION_MODEL":"demo", "TASKBOT_SESSION_EFFORT":"medium"}


@pytest.mark.parametrize("options", [[], ["--iterm", "--restore-iterm"]])
def test_vertical_tabs_requires_iterm_install(monkeypatch, capsys, options):
    monkeypatch.setattr(sys, "argv", ["install", "--vertical-tabs", *options])
    with pytest.raises(SystemExit, match="2"):
        setup.main()
    assert "--vertical-tabs требует установки с --iterm" in capsys.readouterr().err


@pytest.mark.parametrize("variation", ["clean", "wrong_instance", "tasks", "folder", "telegram", "bot", "wrong_page"])
def test_new_panel_before_open(monkeypatch, variation):
    import io
    import json
    monkeypatch.setattr(setup, "INSTANCE", "new")
    base = "http://127.0.0.1:9876"
    onboarding = {"instance": "other" if variation == "wrong_instance" else "new",
                  "has_tasks": False, "status": "new"}
    state = {"projects": ["inbox"], "tasks": ["private"] if variation == "tasks" else [],
             "worktrees": {"demo": []} if variation == "folder" else {}, "local_projects": [],
             "bot": {"running": variation == "bot"}, "telegram_link": None}
    responses = {"/": b"wrong" if variation == "wrong_page" else b"<title>TaskBot</title>",
                 "/api/setup": json.dumps({"telegram": variation == "telegram"}).encode(),
                 "/api/state": json.dumps(state).encode()}

    def fetch(url, timeout):
        assert url.startswith(base) and variation != "wrong_instance"
        data = io.BytesIO(responses[url[len(base):]])
        data.status = 200
        return data

    monkeypatch.setattr(setup, "build_opener", lambda *args: SimpleNamespace(open=fetch))
    if variation == "clean":
        setup.verify_new_panel(base, onboarding)
    else:
        with pytest.raises(SystemExit) as error:
            setup.verify_new_panel(base, onboarding)
        assert "private" not in str(error.value)
