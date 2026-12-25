import asyncio
import json
import time

from tg_inbox import orca as orca_mod
from tg_inbox import web
from tg_inbox.db import DB
from tg_inbox.orca import Orca, OrcaError

WT_A, WT_B = "a::/work/a", "b::/work/b"


def layout(wt, group, active, tabs, leaf=None):
    return {"worktreeId": wt, "root": {"type": "group", "groupId": group, "activeTabId": active,
                                        "tabs": [{"tabId": t, "activeLeafId": leaf or f"{t}-leaf"} for t in tabs]}}


def term(tab, wt, leaf=None, **kw):
    return {"handle": f"h-{tab}", "tabId": tab, "leafId": leaf or f"{tab}-leaf", "worktreeId": wt, **kw}


def test_active_tab_and_focus_follows_switch_in_orca():
    o = Orca("orca")
    o.read_layouts([layout(WT_A, "ga", "t1", ["t1", "t2"]), layout(WT_B, "gb", "t3", ["t3"])])
    # Папка пользователя ещё неизвестна — активные вкладки всех папок считаются на экране
    assert o.is_active(term("t1", WT_A)) and o.is_active(term("t3", WT_B))
    assert not o.is_active(term("t2", WT_A))
    # В Orca переключились на t2 — значит пользователь в папке A
    o.read_layouts([layout(WT_A, "ga", "t2", ["t1", "t2"]), layout(WT_B, "gb", "t3", ["t3"])])
    assert o.is_active(term("t2", WT_A))
    assert not o.is_active(term("t1", WT_A)) and not o.is_active(term("t3", WT_B))


def test_active_tab_in_split_layout_and_pane():
    o = Orca("orca")
    split = {"worktreeId": WT_A, "root": {"type": "split", "children": [
        layout(WT_A, "left", "t1", ["t1"])["root"], layout(WT_A, "right", "t2", ["t2"], leaf="p2")["root"]]}}
    o.read_layouts([split])
    assert o.is_active(term("t1", WT_A))
    assert o.is_active(term("t2", WT_A, leaf="p2"))
    # во вкладке t2 активна другая панель
    assert not o.is_active(term("t2", WT_A, leaf="p9"))


def test_switch_marks_new_tab_at_once():
    o = Orca("orca")
    o.read_layouts([layout(WT_A, "ga", "t1", ["t1", "t2"]), layout(WT_B, "gb", "t3", ["t3"])])
    o._terms = [term("t1", WT_A), term("t2", WT_A), term("t3", WT_B)]

    async def call(*args, timeout=30):
        assert args[:2] == ("terminal", "switch")
        return {"focus": {"handle": "h-t3", "tabId": "t3", "worktreeId": WT_B}}

    o._call = call
    asyncio.run(o.switch("h-t3"))
    assert o.is_active(term("t3", WT_B))
    assert not o.is_active(term("t1", WT_A))
    # Следующий список терминалов уже с t3: смены нет, отметка остаётся
    o.read_layouts([layout(WT_A, "ga", "t1", ["t1", "t2"]), layout(WT_B, "gb", "t3", ["t3"])])
    assert o.is_active(term("t3", WT_B))


def test_activity_from_hooks(monkeypatch):
    o = Orca("orca")
    now = time.time() * 1000
    hooks = [{"tab_id": "t1", "leaf_id": "t1-leaf", "session_id": "s1", "state": "working"},
             {"tab_id": "t2", "leaf_id": "t2-leaf", "session_id": "s2", "state": "blocked"},
             {"tab_id": "t3", "leaf_id": "t3-leaf", "session_id": "s3", "state": "done"}]
    monkeypatch.setattr(orca_mod, "hook_sessions", lambda: hooks)
    assert o.activity(term("t1", WT_A, lastOutputAt=now - 5_000)) == "working"
    # «работает», но вкладка молчит 5 минут — хук «закончил» не дошёл
    assert o.activity(term("t1", WT_A, lastOutputAt=now - 300_000)) == "idle"
    assert o.activity(term("t2", WT_A)) == "waiting"
    assert o.activity(term("t3", WT_A)) == "idle"
    assert o.activity(term("t9", WT_A)) == "idle"
    assert o.terminal_session(term("t2", WT_A)) == "s2"


def test_hook_file_reread_only_when_changed(tmp_path, monkeypatch):
    path = tmp_path / "last-status.json"

    def write(state):
        path.write_text(json.dumps({"entries": {"k": {
            "source": "claude", "tabId": "t1", "paneKey": "t1:t1-leaf",
            "providerSession": {"id": "s1"}, "payload": {"state": state}}}}))

    monkeypatch.setattr(orca_mod, "HOOK_STATUS", path)
    monkeypatch.setattr(orca_mod, "_hooks", (0.0, []))
    write("working")
    assert orca_mod.hook_sessions()[0]["state"] == "working"
    write("done")
    import os
    os.utime(path, (1, 2))
    assert orca_mod.hook_sessions()[0]["state"] == "done"
    # файл посреди записи — прошлое прочитанное, а не пусто
    path.write_text('{"entries": {')
    os.utime(path, (3, 4))
    assert orca_mod.hook_sessions()[0]["state"] == "done"
    path.unlink()
    assert orca_mod.hook_sessions() == []


class FakeRequest:
    def __init__(self, task_id, body=None):
        self.match_info = {"id": str(task_id)}
        self._body = body or {}

    async def json(self):
        return self._body


def make_panel(calls, switch_fails=False):
    panel = web.Panel.__new__(web.Panel)
    panel.db = DB(":memory:")
    panel._agent_locks = {}
    o = Orca("orca")
    panel._wt = []

    async def call(*args, timeout=30):
        calls.append(args[:2])
        if args[:2] == ("terminal", "switch"):
            if switch_fails:
                raise OrcaError("terminal_handle_stale")
            return {"focus": {"handle": args[3], "tabId": "t1", "worktreeId": WT_A}}
        if args[:2] == ("terminal", "list"):
            return {"terminals": [] if switch_fails else [term("t1", WT_A, agentIdentity="codex")], "visualLayouts": []}
        raise AssertionError(args)

    o._call = call
    panel.orca = o
    return panel


def test_agent_click_verifies_provider_before_switch():
    calls = []
    panel = make_panel(calls)
    task_id = panel.db.create_task("задача", "", "")
    panel.db.set_agent(task_id, json.dumps({"handle": "h-t1", "tab_id": "t1", "worktree_id": WT_A}))
    r = asyncio.run(panel.agent_open(FakeRequest(task_id)))
    assert json.loads(r.text) == {"action": "switched"}
    assert calls == [("terminal", "list"), ("terminal", "switch")]


def test_agent_click_falls_back_when_tab_is_gone():
    calls = []
    panel = make_panel(calls, switch_fails=True)
    task_id = panel.db.create_task("задача", "", "")
    panel.db.set_agent(task_id, json.dumps({"handle": "h-old", "tab_id": "t1", "worktree_id": WT_A}))

    async def no_tree(task):
        return None, None

    panel.task_tree = no_tree
    r = asyncio.run(panel.agent_open(FakeRequest(task_id)))
    # быстрый путь не вышел — дальше прежний поиск по списку терминалов
    assert ("terminal", "list") in calls and ("terminal", "switch") not in calls
    assert r.status == 400
