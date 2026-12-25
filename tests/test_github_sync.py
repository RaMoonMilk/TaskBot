import asyncio

from tg_inbox import collector, config, links
from tg_inbox.db import DB


def test_shared_github_cli(monkeypatch, tmp_path):
    for k, v in dict(TELEGRAM_BOT_TOKEN="test", OWNER_USER_ID="1", DATA_DIR=str(tmp_path),
                     GH_BIN="/custom/gh", GH_OWNER="").items():
        monkeypatch.setenv(k, v)
    cfg = config.load()
    assert cfg.gh_bin == "/custom/gh"
    assert cfg.gh_owner == ""


def test_stored_pr_survives_search_failure(monkeypatch):
    db = DB(":memory:")
    task = db.create_task("Test", "", "", config.DEFAULT_PROJECT)
    db.set_card(task, "ABC-1")
    gh = collector.GitHub("gh", "example-team")
    url = "https://github.com/example-team/example/pull/1"
    db.upsert_pr(task, dict(repo="example", number=1, url=url, title="", state="OPEN", card_key="ABC-1"), "github")

    async def search():
        raise RuntimeError("search offline")

    async def prs(refs):
        assert refs == {("example", 1)}
        return [dict(repository={"name": "example"}, number=1, url=url, title="", state="MERGED")]

    monkeypatch.setattr(gh, "my_prs", search)
    monkeypatch.setattr(gh, "prs", prs)
    asyncio.run(collector.collect(db, [task], gh))
    row, = db.task_prs(task)
    assert (row["state"], row["card_key"]) == ("MERGED", "ABC-1")


def test_explicit_links_and_completed_task_refresh_use_one_cli(monkeypatch):
    db = DB(":memory:")
    urls = {"example-a": "https://github.com/example-a/app/pull/1",
            "example-b": "https://github.com/example-b/app/pull/1"}
    task = db.create_task("Test", " ".join(urls.values()), "", "demo")
    other = db.create_task("Other project", urls["example-b"], "", "notes")
    states = {owner: "OPEN" for owner in urls}

    async def prs(self, refs):
        assert self.gh_bin == "/custom/gh"
        assert refs == {("app", 1)}
        return [dict(repository={"name": "app"}, number=1, url=urls[self.owner], title="", state=states[self.owner])]

    monkeypatch.setattr(collector.GitHub, "prs", prs)
    gh = collector.GitHub("/custom/gh", "")
    asyncio.run(collector.collect(db, [task, other], gh))
    assert {row["url"] for row in db.task_prs(task)} == set(urls.values())
    assert {row["url"] for row in db.task_prs(other)} == {urls["example-b"]}

    db.set_status(task, "done")
    db.set_status(other, "done")
    states.update({"example-a": "MERGED", "example-b": "CLOSED"})
    asyncio.run(collector.refresh_pending(db, gh))
    assert {row["url"]: row["state"] for row in db.task_prs(task)} == {
        urls["example-a"]: "MERGED", urls["example-b"]: "CLOSED",
    }
    assert db.task_prs(other)[0]["state"] == "CLOSED"


def test_matching_card_search_respects_project(monkeypatch):
    db = DB(":memory:")
    a = db.create_task("First", "", "", "demo")
    b = db.create_task("Second", "", "", "notes")
    for task in (a, b):
        db.set_card(task, "ABC-1")
    searches = {"demo": "is:pr is:open repo:example-a/app", "notes": "is:pr is:open repo:example-b/app"}
    gh = collector.GitHub("gh", "", searches)

    async def graphql(query, q):
        assert "is:open" not in q
        repo = next(term.removeprefix("repo:") for term in q.split() if term.startswith("repo:"))
        return {"search": {"nodes": [
            dict(repository={"name": "app"}, number=1, url=f"https://github.com/{repo}/pull/1",
                 title="Change for ABC-1", headRefName="feature", state="OPEN"),
        ]}}

    monkeypatch.setattr(gh, "graphql", graphql)
    asyncio.run(collector.collect(db, [a, b], gh))
    assert db.task_prs(a)[0]["repo"] == "example-a/app"
    assert db.task_prs(b)[0]["repo"] == "example-b/app"


def test_explicit_url_does_not_match_same_pr_number_from_other_owner():
    url = "https://github.com/example-a/app/pull/1"
    prs = [dict(repository={"name": "app"}, number=1, url=item, title="", headRefName="")
           for item in (url, url.replace("example-a", "example-b"))]
    assert links.match_prs(url, prs) == prs[:1]


def test_batches_continue_after_error(monkeypatch):
    gh = collector.GitHub("gh", "example-team")

    async def batch(refs):
        if len(refs) == 40:
            raise RuntimeError("offline")
        return refs

    monkeypatch.setattr(gh, "_batch", batch)
    assert asyncio.run(gh.prs({("app", i) for i in range(41)})) == [("app", 40)]
