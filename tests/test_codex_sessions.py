import asyncio
import json
import shlex
import sqlite3

import pytest

from tg_inbox import brain, orca, sessions
from test_hub import FakeOrca, Request, SID, make_panel


def archive(monkeypatch, tmp_path, sid=SID):
    root = tmp_path / "projects"
    monkeypatch.setattr(sessions, "CLAUDE_PROJECTS", root)
    path = root / "-m" / f"{sid}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [
        {"type": "custom-title", "customTitle": "task-1"},
        {"type": "user", "message": {"content": "Запомни метку"}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "метка"},
            {"type": "thinking", "thinking": "скрыто"}]}},
        {"type": "user", "message": {"content": [{"type": "tool_result", "content": "вывод команды"}]}},
    ]
    path.write_text("\n".join(json.dumps(row, ensure_ascii=False) for row in rows))
    return path


def test_transfer_text_only_and_bound_history(monkeypatch, tmp_path):
    path = archive(monkeypatch, tmp_path)
    with path.open("a") as stream:
        for msg in ("x" * 60000, "точка остановки"):
            stream.write("\n" + json.dumps({"type": "assistant", "message": {"content": msg}}, ensure_ascii=False))
    text = sessions.legacy_context(path)
    assert "Запомни метку" in text and "точка остановки" in text and "пропущены" in text
    assert "скрыто" not in text and "вывод команды" not in text and len(text) < 23000


def test_ambiguous_legacy_name_is_not_adopted(monkeypatch, tmp_path):
    archive(monkeypatch, tmp_path)
    assert sessions.named_legacy_session("/m", "task-1") == SID
    archive(monkeypatch, tmp_path, "b" + SID[1:])
    assert sessions.named_legacy_session("/m", "task-1") is None
    assert sessions.named_legacy_session("/other", "task-1") is None


def test_paged_codex_history_can_resume_without_jsonl(monkeypatch, tmp_path):
    monkeypatch.setattr(sessions, "CODEX_HOME", tmp_path)
    path = tmp_path / "missing.jsonl"
    with sqlite3.connect(tmp_path / "state_5.sqlite") as db:
        db.execute("create table threads(id text, rollout_path text)")
        db.execute("insert into threads values(?,?)", (SID, str(path)))
    assert sessions.codex_thread(SID) == path and not path.exists()


def test_actual_orca_sqlite_format(monkeypatch, tmp_path):
    monkeypatch.setattr(orca, "HOOK_STATUS", tmp_path / "last-status.json")
    with sqlite3.connect(tmp_path / "last-status.db") as db:
        db.execute("pragma journal_mode=wal")
        db.execute("create table rows(value text)")
        entry = {"source": "codex", "tabId": "tab", "paneKey": "tab:leaf", "providerSession": {"id": SID},
                 "payload": {"state": "working"}}
        db.execute("insert into rows values (?)", (json.dumps(entry),))
        db.commit()
        assert orca.saved_hook({"tab_id": "tab", "leaf_id": "leaf"})["session_id"] == SID
        entry["payload"]["state"] = "done"
        db.execute("update rows set value=?", (json.dumps(entry),))
        db.commit()
        assert orca.saved_hook({"tab_id": "tab"})["state"] == "done"


def test_live_claude_card_migrates_then_reuses_codex(tmp_path, monkeypatch):
    fake = FakeOrca([{"handle": "old", "tabId": "oldtab", "agentIdentity": "claude"}])
    panel = make_panel(fake, tmp_path, monkeypatch)
    archive(monkeypatch, tmp_path)
    panel.links_for = lambda *args: []
    class PRs:
        async def get(self, project):
            return []
    panel.prs = PRs()
    task_id = panel.db.create_task("проверка", "", "", "proj")
    panel.db.set_agent(task_id, json.dumps({"handle": "old", "tab_id": "oldtab"}))
    req = Request(task_id=task_id)
    assert json.loads(asyncio.run(panel.agent_open(req)).text)["action"] == "migrated"
    assert "Запомни метку" in fake.calls[0][3] and panel.db.get_task(task_id)["session_id"] == SID
    fake.terms[-1]["sid"] = "b" + SID[1:]
    assert json.loads(asyncio.run(panel.agent_open(req)).text)["action"] == "switched"
    assert panel.db.get_task(task_id)["session_id"] == "b" + SID[1:]
    assert ("switch", "old") not in fake.calls
    assert fake.calls[0][-2:] == ("medium", "gpt-6.3-astra")


@pytest.mark.parametrize("kwargs, model, effort", [
    ({}, "gpt-6.3-astra", "medium"),
    ({"model": "gpt-6.3-astra", "effort": "low"}, "gpt-6.3-astra", "low"),
    ({"model": "gpt-6.3-astra", "effort": "ultra"}, "gpt-6.3-astra", "ultra"),
    ({"model": "gpt-6.3-astra", "effort": "max"}, "gpt-6.3-astra", "max"),
])
def test_codex_resume_arguments(monkeypatch, kwargs, model, effort):
    captured = []
    client = orca.Orca("orca")
    async def open_tab(wt, title, command):
        captured.append(command)
        return {}
    monkeypatch.setattr(client, "open_tab", open_tab)
    asyncio.run(client.resume_session("w", "title", SID, "/with spaces/codex", **kwargs))
    assert shlex.split(captured[0]) == [
        "/with spaces/codex", "resume", "--model", model, "-c", f'model_reasoning_effort="{effort}"', SID,
    ]


@pytest.mark.parametrize("kwargs, model, effort", [
    ({}, "gpt-6.3-astra", "medium"),
    ({"model": "gpt-6.3-astra", "effort": "low"}, "gpt-6.3-astra", "low"),
    ({"model": "gpt-6.3-astra", "effort": "ultra"}, "gpt-6.3-astra", "ultra"),
    ({"model": "gpt-6.3-astra", "effort": "max"}, "gpt-6.3-astra", "max"),
])
def test_codex_launch_arguments(monkeypatch, kwargs, model, effort):
    client = orca.Orca("orca")
    captured = []

    async def call(*args, **kwargs):
        captured.append(args)
        if args[:2] == ("agent", "launch"):
            return {"launch": {"outcome": {"handle": "tab"}}}
        return {"terminal": {}}

    monkeypatch.setattr(client, "_call", call)
    monkeypatch.setattr(orca, "saved_hook", lambda _binding: None)
    asyncio.run(client.start_agent("w", "title", "task", **kwargs))
    assert captured[0] == (
        "agent", "launch", "--agent", "codex", "--surface", "terminal", "--model", model,
        "--effort", effort, "--worktree", "id:w", "--prompt", "task", "--focus",
    )


def test_invalid_batch_is_rejected_before_applying_any_operation():
    ops = [{"action":"create", "title":"первая"}, {"action":"update", "task_id": ["ошибка"]}]
    with pytest.raises(ValueError):
        brain.parse_ops(json.dumps({"ops": ops}))


def test_extended_effort_in_orca_terminal(monkeypatch):
    effort = "persistent"
    import shlex
    from unittest.mock import AsyncMock
    client = orca.Orca("orca", "/tools/local codex")
    open_tab = AsyncMock(return_value={"handle": "test"})
    monkeypatch.setattr(client, "open_tab", open_tab)
    prompt = "quoted 'task' $(false)"
    asyncio.run(client.start_agent("w", "title", prompt, model="gpt-6.3-astra", effort=effort))
    assert shlex.split(open_tab.await_args.args[2]) == [
        "/tools/local codex", "--model", "gpt-6.3-astra", "-c", f'model_reasoning_effort="{effort}"', prompt]
