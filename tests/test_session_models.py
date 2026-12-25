import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from tg_inbox import config, web
from tg_inbox.db import DB


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch, tmp_path):
    for name in ("TASKBOT_SESSION_MODEL", "TASKBOT_SESSION_EFFORT", "TASKBOT_PROJECT_MODELS", "TASKBOT_PR_SEARCH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))


def test_defaults_and_partial_project_profiles(monkeypatch):
    panel = object.__new__(web.Panel)
    panel.cfg = config.load(False)
    assert panel.session_settings("demo") == ("gpt-6.3-astra", "medium")

    monkeypatch.setenv("CODEX_MODEL", "chat-only")
    monkeypatch.setenv("TASKBOT_SESSION_MODEL", "gpt-6.3-astra")
    monkeypatch.setenv("TASKBOT_SESSION_EFFORT", "high")
    monkeypatch.setenv("TASKBOT_PROJECT_MODELS", '{"demo":{"effort":"medium"},"other":{"model":"custom"}}')
    panel.cfg = config.load(False)
    assert panel.session_settings("demo") == ("gpt-6.3-astra", "medium")
    assert panel.session_settings("other") == ("custom", "high")
    assert panel.session_settings("third") == ("gpt-6.3-astra", "high")
    assert panel.cfg.codex_model == "chat-only"


@pytest.mark.parametrize(("setting", "value"), [
    ("TASKBOT_SESSION_MODEL", "--help"),
    ("TASKBOT_SESSION_MODEL", "model -c key=value"),
    ("TASKBOT_SESSION_EFFORT", 'medium"'),
    ("TASKBOT_PROJECT_MODELS", "{"),
    ("TASKBOT_PROJECT_MODELS", "[]"),
    ("TASKBOT_PROJECT_MODELS", '{"demo":"gpt-6.3-astra"}'),
    ("TASKBOT_PROJECT_MODELS", '{"demo":{"model":null}}'),
    ("TASKBOT_PROJECT_MODELS", '{"demo":{"effort":["low"]}}'),
    ("TASKBOT_PROJECT_MODELS", '{"demo":{"unknown":"setting"}}'),
])
def test_invalid_model_settings(monkeypatch, setting, value):
    monkeypatch.setenv(setting, value)
    with pytest.raises(ValueError, match=setting):
        config.load(False)


def test_model_passed_to_start_and_resume(monkeypatch, tmp_path):
    monkeypatch.setenv("TASKBOT_PROJECT_MODELS", '{"demo":{"model":"chosen-model","effort":"low"}}')
    panel = object.__new__(web.Panel)
    panel.cfg = config.load(False)
    panel.orca = SimpleNamespace(
        start_agent=AsyncMock(return_value={"handle": "start"}),
        resume_session=AsyncMock(return_value={"handle": "resume"}),
    )
    panel.db = DB(":memory:")
    task_id = panel.db.create_task("test", "", "", project="demo")
    launch = AsyncMock(return_value="started")
    monkeypatch.setattr(web.iterm, "local_path", lambda task: tmp_path)
    monkeypatch.setattr(web.iterm, "launch", launch)
    monkeypatch.setattr(web.sessions, "codex_thread", lambda sid: tmp_path / sid)
    monkeypatch.setattr(web.sessions, "active_turn", lambda sid: False)
    panel.task_prompt = AsyncMock(return_value="new-session prompt")
    settings = {"model": "chosen-model", "effort": "low"}

    async def scenario():
        wt = {"id": "test"}
        rule = web.auto_models.guidance(panel, "demo")
        await panel.open_session(wt, "task", None, "new-session prompt", project="demo", task_id=task_id)
        panel.orca.start_agent.assert_awaited_once_with("test", "task", "new-session prompt" + "\n\n" + rule, **settings)
        panel.orca.start_agent.reset_mock()
        await panel.open_session(wt, "orchestrator", None, "hub prompt", project="demo")
        panel.orca.start_agent.assert_awaited_once_with("test", "orchestrator", "hub prompt" + "\n\n" + rule, **settings)

        sid = "11111111-1111-4111-8111-111111111111"
        await panel.open_session(wt, "task", sid, "", project="demo", task_id=task_id)
        panel.orca.resume_session.assert_awaited_once_with("test", "task", sid, panel.cfg.codex_bin, prompt=web.auto_models.resume(panel.db, "other", "", rule + web.artifact_skill.instruction({"id": task_id})), **settings)

        result = await panel.open_iterm(panel.db.get_task(task_id), force_new=True)
        assert result.status == 200
        assert launch.await_args.args[4:] == ("new-session prompt" + "\n\n" + rule, None, "chosen-model", "low")
        panel.db.set_session(task_id, sid)
        result = await panel.open_iterm(panel.db.get_task(task_id), force_new=False)
        assert result.status == 200
        assert launch.await_args.args[4:] == ("", sid, "chosen-model", "low")

    asyncio.run(scenario())
    panel.db.conn.close()
