import json
from types import SimpleNamespace

import pytest

from tg_inbox import auto_profile, task_sources
from tg_inbox.db import DB


def task(text):
    return dict(id=7, title=text, details="", card="", links=[])


def test_modes():
    row = task("PR #18 https://github.com/example/demo/pull/18")
    source = dict(label="Issues", template="https://github.com/example/demo/issues/{number}")
    task_sources.attach(row, source)
    assert not row["links"] and row["task_document"]["url"] == "/api/tasks/7/document"
    row = task("issue #12 https://github.com/example/demo/issues/12")
    task_sources.attach(row, source)
    assert [x["card_key"] for x in row["links"]] == ["12"]
    assert "task_document" not in row
    row = task("WEB-24 https://example.org/t/WEB-24")
    task_sources.attach(row, dict(label="Board", template="https://example.org/t/{key}"))
    assert [x["url"] for x in row["links"]] == ["https://example.org/t/WEB-24"]
    original = row["links"].copy()
    task_sources.attach(row, None)
    assert row["links"] == original and "task_document" not in row
    row = task("https://example.org/doc/my-page")
    task_sources.attach(row, dict(label="Pages", template="https://example.org/doc/"))
    assert row["links"][0]["card_key"] == "my-page"


def test_project_proposal(tmp_path):
    panel = SimpleNamespace(db=DB(tmp_path/"db"), cfg=SimpleNamespace(data_dir=tmp_path))
    key = auto_profile.digest(["demo", str(tmp_path)])
    folder = auto_profile.prepare(panel,"demo",tmp_path,key)
    assert json.loads((folder/"context.json").read_text())["linksBase"] == 0
    def write(url):
        (folder/"task-links.json").write_text(json.dumps(dict(base=0,label="Board",template=url)))
        return auto_profile.snapshot(panel,tmp_path,key)
    for bad in ("javascript:alert(1)", "https://a:b@example.org/", "https://example.org/?secret=1",
                "https://example.org/../{key}", "https://example.org/{key}/{number}"):
        assert write(bad)["taskLinks"]["warning"]
    first = write("")
    data = write("https://example.org/tasks/{key}")
    def apply(action,rev):
        auto_profile.change_profile(panel,tmp_path,key,"demo",dict(action=action,revision=rev),
                                    auto_profile.snapshot(panel,tmp_path,key))
    with pytest.raises(ValueError):
        apply("apply-links",first["revision"])
    apply("apply-links",data["revision"])
    updated = auto_profile.snapshot(panel,tmp_path,key)
    assert updated["taskLinks"]["current"] == data["taskLinks"]["draft"]
    assert updated["taskLinks"]["draft"] is None
    assert task_sources.history(panel,"other")["current"] is None
    apply("rollback-links",updated["revision"])
    assert task_sources.history(panel,key)["current"] is None
    assert panel.db.get_setting("auto-profile."+key) is None
    panel.db.conn.close()
