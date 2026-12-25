import asyncio
from contextlib import closing
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from tg_inbox import auto_profile, setup_session
from tg_inbox.db import DB
from tg_inbox.web import Panel, guard


def test_setup_preview_update_resume_and_rollback(tmp_path, monkeypatch):
    clock = iter((1_780_000_000_123_456_789, 1_780_000_001_456_789_123))
    monkeypatch.setattr(auto_profile, "time_ns", lambda: next(clock))
    panel = object.__new__(Panel)
    db = panel.db = DB(tmp_path / "tasks.db")
    panel.cfg = SimpleNamespace(data_dir=tmp_path, codex_bin="/usr/bin/true", card_url="")
    panel.prs = SimpleNamespace(get=AsyncMock(return_value=[]))
    panel.links_for = lambda *args: []
    paths = {}
    for name in ("studio", "other"):
        (tmp_path / name).mkdir()
        paths[name] = [{"path": str(tmp_path / name)}]
    panel.repos = AsyncMock(return_value=paths)
    task = db.create_task("Run", "", "", "studio")
    disabled = db.create_task("Manual", "", "", "studio")
    other = db.create_task("Other", "", "", "other")
    with db.conn:
        db.conn.execute("UPDATE tasks SET auto_enabled=(id != ?)", (disabled,))
    terminal = AsyncMock(return_value="test-tab")
    monkeypatch.setattr(setup_session, "terminal", terminal)
    app = web.Application(middlewares=[guard])
    auto_profile.install(app, panel)
    setup_session.install(app, panel)

    async def run():
        async with TestClient(TestServer(app)) as c:
            origin = {"Origin": str(c.make_url("/")).rstrip("/")}
            url = "/api/auto-profile"
            async def view():
                return await (await c.get(url + "?project=studio")).json()

            async def change(state, action="apply", status=200):
                response = await c.post(url, headers=origin, json={
                    "project": "studio", "action": action, "revision": state["revision"]})
                assert response.status == status
                return await response.json()

            async def setup(name):
                return await c.post("/api/setup/automation", headers=origin,
                                    json={"terminal": "terminal", "project": name})

            assert (await setup("../../other")).status >= 400
            terminal.assert_not_awaited()
            assert (await setup("studio")).status == 200
            script = Path(terminal.await_args.args[1].split()[-1])
            _, key = await auto_profile.project_scope(panel, "studio")
            folder = auto_profile.directory(panel, key)
            try:
                assert str(folder) in script.read_text()
                assert json.loads((folder / "context.json").read_text())["root"] == paths["studio"][0]["path"]
            finally:
                script.unlink(missing_ok=True)
            assert (await c.post(url, json={})).status == 403
            assert (await (await c.get(url)).json())["updatedAt"] is None
            initial = await view()
            assert set(initial["templates"]) == set(auto_profile.SKILLS)
            assert initial["updatedAt"] is None
            path = folder / "draft.json"
            path.write_text('{"base":0,"skills":{}}')
            invalid = await view()
            assert invalid["warning"]
            await change(invalid, status=409)

            def write(base, text):
                path.write_text(json.dumps({"base": base, "skills": dict.fromkeys(auto_profile.SKILLS, text)}))

            write(0, "studio-v1")
            draft = await view()
            assert not draft["current"]
            assert "studio-v1" not in await panel.task_prompt(db.get_task(task))
            write(0, "newer")
            await change(draft, status=409)
            write(0, "studio-v1")
            saved = await change(draft)
            assert saved["current"] == draft["draft"] and not saved["draft"]
            assert saved["updatedAt"] == 1_780_000_000_123
            (folder / "task-links.json").write_text(json.dumps({
                "base": 0, "label": "Issues", "template": "https://example.org/issues/{number}",
            }))
            linked = await change(await view(), "apply-links")
            assert linked["taskLinks"]["current"]["label"] == "Issues"
            assert linked["updatedAt"] == saved["updatedAt"]
            unlinked = await change(linked, "rollback-links")
            assert unlinked["taskLinks"]["current"] is None
            assert unlinked["updatedAt"] == saved["updatedAt"]
            assert "studio-v1" in await panel.task_prompt(db.get_task(task))
            assert "studio-v1" in await panel.auto_resume(db.get_task(task))
            assert "studio-v1" not in await panel.task_prompt(db.get_task(other))
            for ticket in (other, disabled):
                assert not await panel.auto_resume(db.get_task(ticket))
            assert "TaskBot Auto" not in await panel.task_prompt(db.get_task(disabled))
            write(1, "studio-v2")
            updated = await change(await view())
            assert updated["updatedAt"] == 1_780_000_001_456
            assert "studio-v2" in await panel.auto_resume(db.get_task(task))
            restored = await change(updated, "rollback")
            assert restored["current"] == saved["current"] and not restored["rollback"]
            assert restored["updatedAt"] == saved["updatedAt"]
            paths["studio"] = paths["other"]
            assert not (await view())["current"]
            assert "studio-v1" not in await panel.task_prompt(db.get_task(task))

    try:
        asyncio.run(run())
    finally:
        db.conn.close()


def test_skill_precedence_and_resume(tmp_path, monkeypatch):
    from tg_inbox import automation

    panel = object.__new__(Panel)
    panel.cfg = SimpleNamespace(data_dir=tmp_path / "instance")
    panel.db = DB(":memory:")
    main, work = tmp_path / "main", tmp_path / "work"
    monkeypatch.setenv("HOME", str(tmp_path))
    task = dict(id=1, project="demo", auto_enabled=True, auto_pending=False)
    key = auto_profile.digest(["demo", str(main)])
    mapping = panel.cfg.data_dir / "auto-sources" / (key + ".json")
    mapping.parent.mkdir(parents=True)
    mapping.write_text(json.dumps({"full-loop": "~/private/SKILL.md", "review": "skills/audit/SKILL.md"}))
    saved = {k: "note-" + k for k in auto_profile.SKILLS}
    panel.db.set_setting("auto-profile." + key, json.dumps({"current": saved}))

    def skill(root, folder):
        path = root / folder / "SKILL.md"
        path.parent.mkdir(parents=True)
        path.write_text("Only the selected file location should be passed")
        return path

    private = skill(tmp_path, "private")
    project = skill(main, ".agents/skills/full-loop")
    checkout = skill(work, ".codex/skills/full-loop")
    review = skill(main, "skills/audit")
    skill(work, ".claude/skills/root-first").write_text("   ")
    outside = work / "skills/finish-task/SKILL.md"
    outside.parent.mkdir(parents=True)
    outside.symlink_to(private)

    def resolve():
        return asyncio.run(panel.auto_rules(task, work, {"path": str(main)}))

    rules = resolve()
    assert str(checkout) in rules and str(project) not in rules and str(private) not in rules
    assert str(review) in rules and "note-review" not in rules
    assert "note-full-loop" not in rules and "full-loop.md" not in rules
    assert "Only the selected" not in rules
    for name in ("finish-task", "root-first", "taskbot-ping"):
        assert "note-" + name in rules and name + ".md" in rules
    automation.applied(panel.db, task, rules, "orca")
    assert not asyncio.run(panel.auto_resume(task, resolve()))
    checkout.unlink()
    assert str(project) in resolve()
    project.unlink()
    assert str(private) in asyncio.run(panel.auto_resume(task, resolve()))
    private.unlink()
    assert "note-full-loop" in resolve() and "full-loop.md" in resolve()
    assert "note-review" not in resolve()
    task["auto_enabled"] = False
    assert not resolve()
    panel.db.conn.close()


def test_generate_selected_files_protect_sources_and_restore(tmp_path, monkeypatch):
    clock = iter((1_780_000_000_123_456_789, 1_780_000_001_456_789_123))
    monkeypatch.setattr(auto_profile, "time_ns", lambda: next(clock))
    panel = object.__new__(Panel)
    panel.db = DB(tmp_path / "panel.db")
    panel.cfg = SimpleNamespace(data_dir=tmp_path / "instance")
    main, other = tmp_path / "studio", tmp_path / "other"
    main.mkdir()
    other.mkdir()
    panel.repos = AsyncMock(return_value={"studio": [{"path": str(main)}], "other": [{"path": str(other)}]})
    monkeypatch.setenv("HOME", str(tmp_path))
    personal = tmp_path / "personal/SKILL.md"
    personal.parent.mkdir()
    personal.write_text("original")
    key = auto_profile.digest(["studio", str(main)])
    mapping = panel.cfg.data_dir / "auto-sources" / (key + ".json")
    mapping.parent.mkdir(parents=True)
    mapping.write_text(json.dumps({"review": "~/personal/SKILL.md"}))
    task_id = panel.db.create_task("test", "", "", "studio")
    manual_id = panel.db.create_task("manual", "", "", "studio")
    with panel.db.conn:
        panel.db.conn.execute("UPDATE tasks SET auto_enabled=(id=?)", (task_id,))
    app = web.Application(middlewares=[guard])
    auto_profile.install(app, panel)

    async def run():
        async with TestClient(TestServer(app)) as client:
            url = "/api/auto-profile"
            headers = {"Origin": str(client.make_url("/")).rstrip("/")}

            async def view(project="studio"):
                return await (await client.get(url, params={"project": project})).json()

            async def submit(data, skills, status=200, action="generate"):
                res = await client.post(url, headers=headers, json={
                    "project": "studio", "action": action, "revision": data["revision"], "skills": skills})
                assert res.status == status
                return await res.json()

            def draft(version, text):
                cwd = auto_profile.prepare(panel, "studio", main, key)
                context = json.loads((cwd / "context.json").read_text())
                assert context["base"] == version
                (cwd / "draft.json").write_text(json.dumps({
                    "base": version, "skills": {name: text + name for name in auto_profile.SKILLS}}))
                return context

            draft(0, "original-")
            initial = await view()
            assert "review" not in initial["preview"]
            protected = main / ".agents/skills/root-first/SKILL.md"
            protected.parent.mkdir(parents=True)
            protected.write_text("project-owned")
            await submit(initial, ["root-first"], 409)
            state = await view()
            for invalid in ([], ["review"], ["root-first"], ["../escape"], ["full-loop"] * 2):
                await submit(state, invalid, 409)
            assert not auto_profile.generated_directory(panel, key).exists()
            saved = await submit(state, ["full-loop", "finish-task"])
            assert saved["updatedAt"] == 1_780_000_000_123
            assert set(saved["files"]) == {"full-loop", "finish-task"}
            assert saved["sources"]["taskbot-ping"]["kind"] == "builtin"
            assert not (await view("other"))["files"]
            assert not panel.db.get_task(manual_id)["auto_pending"]
            first = panel.cfg.data_dir / saved["sources"]["full-loop"]["path"]
            assert first.read_text() == state["preview"]["full-loop"]
            assert first.stat().st_mode & 0o077 == 0
            assert "name: full-loop" in first.read_text() and "original-full-loop" in first.read_text()
            rules = await panel.auto_rules(panel.db.get_task(task_id))
            assert str(first) in rules and str(protected) in rules and str(personal) in rules
            assert not await panel.auto_rules(panel.db.get_task(manual_id))
            assert "original-full-loop" == draft(1, "updated-")["current"]["full-loop"]
            updated = await submit(await view(), ["full-loop"])
            assert updated["updatedAt"] == 1_780_000_001_456
            assert updated["files"]["finish-task"] == saved["files"]["finish-task"]
            assert "updated-full-loop" in updated["files"]["full-loop"]
            assert first.read_text() == saved["files"]["full-loop"]
            restored = await submit(updated, [], action="rollback")
            assert restored["files"] == saved["files"]
            assert restored["updatedAt"] == saved["updatedAt"]
            assert str(first) in await panel.auto_rules(panel.db.get_task(task_id))
            assert protected.read_text() == "project-owned" and personal.read_text() == "original"
            for name in ("full-loop", "finish-task", "taskbot-ping"):
                path = main / ".agents/skills" / name / "SKILL.md"
                path.parent.mkdir()
                path.write_text("existing")
            assert not (await view())["files"]
            with pytest.raises(ValueError):
                auto_profile.prepare(panel, "studio", main, key)

    try:
        asyncio.run(run())
    finally:
        panel.db.conn.close()


def test_legacy_profile_timestamp_uses_valid_generated_files(tmp_path):
    panel = SimpleNamespace(cfg=SimpleNamespace(data_dir=tmp_path), db=DB(":memory:"))
    root = tmp_path / "studio"
    root.mkdir()
    key = auto_profile.digest(["studio", str(root)])
    storage = auto_profile.generated_directory(panel, key)

    def skill(version, name, text, modified):
        path = storage / version / name / "SKILL.md"
        path.parent.mkdir(parents=True)
        path.write_text(text)
        os.utime(path, ns=(modified, modified))
        return path, {"folder": version, "note": text}

    _, previous = skill("v-previous", "full-loop", "Older skill", 1_700_000_000_111_000_000)
    current_path, current = skill("v-current", "full-loop", "Current skill", 1_700_000_000_222_000_000)
    _, invalid = skill("v-current", "review", "   ", 1_700_000_000_444_000_000)
    _, unchanged = skill("v-unchanged", "finish-task", "Other skill", 1_700_000_000_100_000_000)
    saved = {
        "version": 2, "current": None, "previous": None,
        "generated": {"full-loop": current, "review": invalid, "finish-task": unchanged},
        "previous_generated": {"full-loop": previous},
    }
    with closing(panel.db.conn):
        panel.db.set_setting("auto-profile." + key, json.dumps(saved))
        snapshot = auto_profile.snapshot(panel, root, key)
        assert snapshot["updatedAt"] == 1_700_000_000_222
        modified = 1_700_000_000_333_000_000
        os.utime(current_path, ns=(modified, modified))
        updated = auto_profile.snapshot(panel, root, key)
        assert updated["updatedAt"] == 1_700_000_000_333
        assert updated["revision"] == snapshot["revision"]
        assert auto_profile.history(panel, key) == saved
        auto_profile.change_profile(panel, root, key, "studio",
                                    {"action": "rollback", "revision": updated["revision"]}, updated)
        assert auto_profile.snapshot(panel, root, key)["updatedAt"] == 1_700_000_000_111
