import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest

from tg_inbox import artifact_skill as skill, auto_profile
from tg_inbox.db import DB


def test_generation_and_safe_replacement(tmp_path, monkeypatch):
    db = DB(tmp_path / "tasks.db")
    n = db.create_task("WEB-24", "test", "", "demo")
    panel = SimpleNamespace(db=db, cfg=SimpleNamespace(codex_bin="codex"),
                            repos=AsyncMock(return_value={"demo": [{"path": str(tmp_path)}]}),
                            links_for=lambda *_: [], prs=SimpleNamespace(get=AsyncMock(return_value=[])))
    key = auto_profile.digest(["demo", str(tmp_path.resolve())])
    db.set_setting("task-links." + key, json.dumps({"current": {"label":"Board","template":"https://example.org/{key}"}}))
    html = (skill.SKILL / "example.html").read_text()
    sid = "11111111-1111-1111-1111-111111111111"
    term = {"handle": "target", "agentIdentity": "codex"}
    panel.orca = SimpleNamespace(session_terminal=AsyncMock(return_value=term),
                                 terminal_session=Mock(return_value=sid),
                                 activity=Mock(return_value="idle"), send=AsyncMock())
    monkeypatch.setattr(skill.sessions, "active_turn", lambda _: False)

    async def main():
        app = web.Application()
        skill.install(app, panel)
        async with TestClient(TestServer(app)) as c:
            url = f"/api/tasks/{n}/report"
            headers = {"Origin": str(c.make_url("/")).rstrip("/")}
            assert (await c.get(url)).status == 404
            assert (await c.post(url,json={})).status == 403
            request = {"session_id": sid, "terminal": "orca"}
            async def post(data):
                return (await c.post(url, json=data, headers=headers)).status
            assert await post(request) == 409
            db.set_session(n, sid)
            panel.orca.terminal_session.return_value = "wrong"
            assert await post(request) == 409
            panel.orca.terminal_session.return_value = sid
            panel.orca.activity.return_value = "working"
            assert await post(request) == 409
            panel.orca.send.assert_not_called()
            panel.orca.activity.return_value = "idle"
            assert await post(request) == 202
            assert await post(request) == 409
            panel.orca.send.assert_awaited_once()
            handle, prompt = panel.orca.send.await_args.args
            assert handle == "target" and "--context" in prompt and "--html" in prompt
            assert "WEB-24" not in prompt
            context = await (await c.post(url, json={"session_id":sid,"context":True},headers=headers)).json()
            assert context["task"]["title"] == "WEB-24"
            save = dict(session_id=sid, html=html, revision=context["revision"])
            assert await post(dict(save, session_id="other")) == 409
            assert await post(save) == 200
            assert not panel.report_busy(db.get_task(n))
            response = await c.get(url)
            assert "script-src 'none'" in response.headers["Content-Security-Policy"]
            old = await response.text()
            assert 'href="https://example.org/WEB-24"' in old
            assert await post(dict(save, html="<html><body><script>bad()</script></body></html>")) == 502
            db.edit_task(n, "changed", "", "", "demo")
            assert await post(save) == 409
            db.set_setting(skill.iterm.key(db.get_task(n)), json.dumps(dict(
                project="demo", sid=sid, tab="tab", worktree=db.get_task(n)["worktree"])))
            control = AsyncMock(return_value="")
            monkeypatch.setattr(skill.iterm, "control", control)
            assert await post(dict(request, terminal="iterm")) == 409
            positions = iter([3, 4])
            monkeypatch.setattr(skill.sessions, "prompt_position", lambda *_: next(positions))
            control.return_value = "tab"
            assert await post(dict(request, terminal="iterm")) == 202
            assert control.await_args.args[:2] == ("prompt", "tab")
            assert control.await_args.args[-1] == sid
            panel.orca.send.assert_awaited_once()
            assert await (await c.get(url)).text() == old
            assert skill.reports(db) == {n}
    asyncio.run(main())
    db.conn.close()


def test_unsafe_html_rejected():
    for bad in ('<iframe></iframe>', '<meta http-equiv="refresh">','<img src="foo">','<a href="/">foo</a>'):
        with pytest.raises(ValueError):
            skill.render("<html><body>"+bad+"</body></html>", [])
