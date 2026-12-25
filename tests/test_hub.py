"""Оркестратор проекта и рабочая копия под карточку."""

import asyncio
import json

from tg_inbox import sessions, orca, web
from types import SimpleNamespace
from tg_inbox.db import DB
from tg_inbox.orca import OrcaError

MAIN = {"id": "r::/m", "name": "proj", "path": "/m", "repo_id": "r", "is_main": True}
COPY = {"id": "r::/c", "name": "hub-1", "path": "/c", "repo_id": "r", "is_main": False}
SID = "a9a3cab5-d624-4c5e-8f0a-000000000001"


class FakeOrca:
    def __init__(self, terms=(), stale=False):
        self.terms = list(terms)
        self.stale = stale
        self.calls = []
        self._terms_at = 1

    async def switch(self, handle):
        self.calls.append(("switch", handle))
        if self.stale:
            raise OrcaError("terminal_handle_stale")

    async def resolve(self, agent):
        return next((t for t in self.terms if t["tabId"] == agent.get("tab_id")), None)

    async def session_terminal(self, sid):
        return None

    async def terminals(self, max_age=5):
        return self.terms

    def terminal_session(self, term):
        return term.get("sid")

    def activity(self, term):
        return "idle"

    def is_active(self, term):
        return False

    async def start_agent(self, worktree_id, title, command, *, effort, model):
        self.terms.append({"handle": "new", "tabId": "t-new", "agentIdentity": "codex", "worktreeId": worktree_id})
        self.calls.append(("open", worktree_id, title, command, effort, model))
        return {"handle": "new", "tab_id": "t-new", "worktree_id": worktree_id, "provider": "codex"}

    async def resume_session(self, worktree_id, title, session_id, command, *, effort, model, prompt=""):
        self.calls.append(("resume", worktree_id, title, session_id, effort, model))
        return {"handle": "res", "tab_id": "t-res", "worktree_id": worktree_id}

    async def create_worktree(self, repo_id, name, branch):
        self.calls.append(("create", repo_id, name, branch))
        return "/created"

    async def worktrees(self):
        return [MAIN, COPY]


class Request:
    def __init__(self, body=None, task_id=None):
        self._body = body or {}
        self.match_info = {"id": str(task_id)}

    async def json(self):
        return self._body


def make_panel(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "CODEX_HOME", tmp_path / "codex")
    monkeypatch.setattr(sessions, "CLAUDE_PROJECTS", tmp_path / "projects")
    panel = web.Panel.__new__(web.Panel)
    panel.cfg = SimpleNamespace(codex_bin="codex", data_dir=tmp_path)
    panel.db = DB(":memory:")
    panel.orca = fake
    panel._agent_locks = {}
    panel._hub_locks = {}
    panel._wt = [MAIN, COPY]
    panel._wt_at = 0.0

    async def repos():
        return {"proj": [MAIN, COPY]}

    panel.repos = repos
    return panel


def open_hub(panel, project="proj"):
    return asyncio.run(panel.hub_open(Request({"project": project})))


def test_rules_from_template_and_existing_file_is_kept(tmp_path):
    path = orca.hub_rules("proj", str(tmp_path))
    assert path == tmp_path / ".claude/HUB.md"
    text = path.read_text()
    assert "оркестратора proj" in text and "{project}" not in text and "fix.sh" not in text
    assert "## Правила проекта: заполнить" in text
    path.write_text("своё")
    assert orca.hub_rules("proj", str(tmp_path)).read_text() == "своё"


def test_hub_created_then_switched(tmp_path, monkeypatch):
    fake = FakeOrca()
    panel = make_panel(fake, tmp_path, monkeypatch)
    # основная копия в тесте не существует: HUB.md кладём во временную
    main = {**MAIN, "path": str(tmp_path)}

    async def repos():
        return {"proj": [main]}

    panel.repos = repos
    assert json.loads(open_hub(panel).text) == {"action": "started"}
    kind, worktree, title, command, effort, model = fake.calls[0]
    assert (kind, worktree, title, effort, model) == ("open", "r::/m", "Hub proj", "medium", "gpt-6.3-astra")
    assert "оркестратор проекта proj" in command and str(tmp_path / ".claude/HUB.md") in command
    assert json.loads(panel.db.get_setting("hub.proj.agent"))["tab_id"] == "t-new"
    assert json.loads(open_hub(panel).text) == {"action": "switched"}
    assert fake.calls[-1] == ("switch", "new")


def test_hub_resumes_only_session_with_transcript(tmp_path, monkeypatch):
    fake = FakeOrca(stale=True)
    panel = make_panel(fake, tmp_path, monkeypatch)
    main = {**MAIN, "path": str(tmp_path)}

    async def repos():
        return {"proj": [main]}

    panel.repos = repos
    panel.db.set_setting("hub.proj.agent", json.dumps({"handle": "old", "tab_id": "gone"}))
    panel.db.set_setting("hub.proj.session_id", SID)
    # Без архива панель показывает явное сообщение
    assert json.loads(open_hub(panel).text) == {"action": "missing_history"}
    transcript = tmp_path / "codex/sessions/2026" / f"rollout-date-{SID}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.write_text("{}")
    panel.db.set_setting("hub.proj.agent", json.dumps({"handle": "old", "tab_id": "gone"}))
    assert json.loads(open_hub(panel).text) == {"action": "resumed"}
    assert fake.calls[-1] == ("resume", "r::/m", "Hub proj", SID, "medium", "gpt-6.3-astra")


def test_unknown_project_is_refused(tmp_path, monkeypatch):
    panel = make_panel(FakeOrca(), tmp_path, monkeypatch)
    assert open_hub(panel, "нет такого").status == 400
    assert open_hub(panel, "").status == 400


def test_hub_state_tracks_session_and_new_handle(tmp_path, monkeypatch):
    term = {"handle": "h2", "tabId": "t1", "title": "Hub proj", "agentIdentity": "codex", "sid": SID}
    panel = make_panel(FakeOrca([term]), tmp_path, monkeypatch)
    panel.db.set_setting("hub.proj.agent", json.dumps({"handle": "h1", "tab_id": "t1"}))
    states = asyncio.run(panel.hub_states())
    assert states["proj"]["alive"] is True and states["proj"]["activity"] == "idle"
    assert panel.db.get_setting("hub.proj.session_id") == SID
    assert json.loads(panel.db.get_setting("hub.proj.agent"))["handle"] == "h2"
    # после /clear во вкладке другая сессия — её и продолжать
    term["sid"] = "b" + SID[1:]
    asyncio.run(panel.hub_states())
    assert panel.db.get_setting("hub.proj.session_id") == "b" + SID[1:]
    panel.orca.terms = []
    assert asyncio.run(panel.hub_states())["proj"] == {"alive": False, "session": True}


def test_hub_tab_is_not_offered_to_tasks(tmp_path, monkeypatch):
    term = {"handle": "h", "tabId": "t1", "agentIdentity": "codex", "title": "#1 задача", "preview": "DEMO-42"}
    panel = make_panel(FakeOrca([term]), tmp_path, monkeypatch)
    task_id = panel.db.create_task("задача", "DEMO-42", "", "proj")
    task = panel.db.get_task(task_id)
    assert panel.match_terminals(task, [term])[0] == [term]
    panel.db.set_setting("hub.proj.agent", json.dumps({"handle": "h", "tab_id": "t1"}))
    assert panel.match_terminals(task, [term]) == ([], [])


def worktree(panel, task_id):
    return asyncio.run(panel.task_worktree(Request(task_id=task_id)))


def test_worktree_created_and_written_to_card(tmp_path, monkeypatch):
    fake = FakeOrca()
    panel = make_panel(fake, tmp_path, monkeypatch)
    panel.db.create_task("другая", "", "", "proj")
    task_id = panel.db.create_task("задача", "", "", "proj")
    panel.db.set_agent(task_id, "{}")
    panel.db.set_session(task_id, SID)
    r = worktree(panel, task_id)
    assert json.loads(r.text) == {"path": "/created"}
    assert fake.calls == [("create", "r", f"hub-{task_id}", f"task-{task_id}")]
    task = panel.db.get_task(task_id)
    assert task["worktree"] == "/created"
    # сессия привязана к старой папке
    assert task["agent"] is None and task["session_id"] is None


def test_worktree_repeat_returns_existing_and_keeps_agent(tmp_path, monkeypatch):
    fake = FakeOrca()
    panel = make_panel(fake, tmp_path, monkeypatch)
    task_id = panel.db.create_task("задача", "", "", "proj")
    panel.db.set_worktree(task_id, "/c")
    panel.db.set_session(task_id, SID)
    assert json.loads(worktree(panel, task_id).text) == {"path": "/c"}
    assert fake.calls == [] and panel.db.get_task(task_id)["session_id"] == SID


def test_worktree_finds_copy_left_by_interrupted_call(tmp_path, monkeypatch):
    fake = FakeOrca()
    panel = make_panel(fake, tmp_path, monkeypatch)
    # у первой задачи id=1: копия hub-1 уже есть, а в карточку записать не успели
    task_id = panel.db.create_task("задача", "", "", "proj")
    assert json.loads(worktree(panel, task_id).text) == {"path": "/c"}
    assert fake.calls == [] and panel.db.get_task(task_id)["worktree"] == "/c"


def test_worktree_refused_for_unknown(tmp_path, monkeypatch):
    fake = FakeOrca()
    panel = make_panel(fake, tmp_path, monkeypatch)
    other = panel.db.create_task("задача", "", "", "нет такого")
    assert worktree(panel, other).status == 400
    assert fake.calls == []


# --- забрать открытые сессии ---
def session_tab(tab, title, sid=None, path="/m", identity=None):
    return {"handle": f"h-{tab}", "tabId": tab, "title": title, "sid": sid, "worktreePath": path, "agentIdentity": identity or ("codex" if sid and not title.startswith("..") else None)}


def adopt_panel(terms, tmp_path, monkeypatch):
    monkeypatch.setattr(web, "ADOPT_PROJECTS", ("proj",))
    return make_panel(FakeOrca(terms), tmp_path, monkeypatch)


def plan(panel):
    return panel.adopt_plan("proj", ["/m", "/c"], panel.orca.terms)


def test_adopt_skips_what_is_already_accounted_for(tmp_path, monkeypatch):
    closed_sid, foreign_sid = "s-closed", "s-foreign"
    terms = [
        session_tab("shell", "..mus/hub-probe", sid="stale"),      # оболочка, Claude вышел
        session_tab("plain", "zsh"),                               # не Claude
        session_tab("hub", "hub", sid="s-hub"),                    # оркестратор
        session_tab("bound", "занята", identity="codex"),         # уже у карточки
        session_tab("closed", "task-probe", sid=closed_sid),       # сессия закрытой карточки
        session_tab("foreign", "чужая", sid=foreign_sid),          # сессия карточки другого проекта
        session_tab("other", "другой репозиторий", sid="x", path="/elsewhere"),
    ]
    panel = adopt_panel(terms, tmp_path, monkeypatch)
    panel.db.set_setting("hub.proj.agent", json.dumps({"handle": "h-hub", "tab_id": "hub"}))
    bound = panel.db.create_task("занятая", "", "", "proj")
    panel.db.set_agent(bound, json.dumps({"tab_id": "bound"}))
    closed = panel.db.create_task("закрытая", "", "", "proj")
    panel.db.set_session(closed, closed_sid)
    panel.db.set_status(closed, "done")
    foreign = panel.db.create_task("чужая", "", "", "другой")
    panel.db.set_session(foreign, foreign_sid)
    assert plan(panel) == []


def test_adopt_links_existing_card_and_creates_only_for_the_rest(tmp_path, monkeypatch):
    terms = [
        session_tab("by-sid", "любой заголовок", sid="s1"),
        session_tab("by-name", "task-2", sid="s2", path="/c"),
        session_tab("by-title", "Своя карточка", identity="codex"),
        session_tab("new", "Новая работа", sid="s4", identity="codex", path="/c"),
    ]
    panel = adopt_panel(terms, tmp_path, monkeypatch)
    first = panel.db.create_task("с сессией", "", "", "proj")
    panel.db.set_session(first, "s1")
    panel.db.create_task("по имени", "", "", "proj")  # id=2
    third = panel.db.create_task("Своя карточка", "", "", "proj")
    items = {i["tab"]: i for i in plan(panel)}
    assert items["by-sid"]["task_id"] == first and items["by-name"]["task_id"] == 2 and items["by-title"]["task_id"] == third
    assert items["new"]["task_id"] is None and items["new"]["folder"] == "c"

    run = lambda tabs: json.loads(asyncio.run(panel.adopt_run(Request({"project": "proj", "tabs": tabs}))).text)
    # выполняется только показанное: вкладки, которой не было в списке, не касаемся
    assert run(["by-sid", "by-name", "by-title"]) == {"linked": 3, "created": 0}
    assert plan(panel)[0]["tab"] == "new" and len(plan(panel)) == 1
    assert run(["new"]) == {"linked": 0, "created": 1}
    task = panel.db.get_task(4)
    assert task["title"] == "Новая работа" and task["project"] == "proj" and task["session_id"] == "s4" and task["worktree"] == "/c"
    # повтор ничего не плодит и ни одной вкладки не трогает
    assert run(["by-sid", "by-name", "by-title", "new"]) == {"linked": 0, "created": 0}
    assert len(panel.db.all_tasks()) == 4
    assert panel.orca.calls == []


def test_two_tabs_do_not_share_one_card(tmp_path, monkeypatch):
    terms = [session_tab("a", "Своя карточка", identity="codex"), session_tab("b", "Своя карточка", identity="codex")]
    panel = adopt_panel(terms, tmp_path, monkeypatch)
    task_id = panel.db.create_task("Своя карточка", "", "", "proj")
    assert [i["task_id"] for i in plan(panel)] == [task_id, None]


def test_adopt_only_in_allowed_project(tmp_path, monkeypatch):
    panel = adopt_panel([session_tab("a", "x", identity="codex")], tmp_path, monkeypatch)
    r = asyncio.run(panel.adopt_run(Request({"project": "other", "tabs": ["a"]})))
    assert r.status == 400 and panel.db.all_tasks() == []
    preview = asyncio.run(panel.adopt_preview(type("R", (), {"query": {"project": "other"}})()))
    assert preview.status == 400
