import asyncio

from tg_inbox import ping

PR = "https://github.com/example-team/app/pull/42"
SHA = "abc"


def run(run_id, *, status="completed", conclusion="success", sha=SHA, number=42):
    return {
        "id": run_id,
        "created_at": f"2026-01-01T00:00:{run_id:02}Z",
        "status": status,
        "conclusion": conclusion,
        "head_sha": sha,
        "pull_requests": [{"number": number}],
    }


def test_full_ignores_skipped_runs_but_waits_for_newest_run(monkeypatch):
    runs = [run(1), run(2, conclusion="skipped"), run(3, number=99), run(4, sha="old")]

    async def github(binary, *args):
        assert binary == "gh"
        assert args[3].endswith("/workflows/full-tests.yml/runs")
        return {"total_count": len(runs), "workflow_runs": runs}


    monkeypatch.setattr(ping, "github", github)
    assert asyncio.run(ping.workflow_passed("gh", PR, SHA, "full"))
    runs.append(run(5, status="in_progress", conclusion=None))
    assert not asyncio.run(ping.workflow_passed("gh", PR, SHA, "full"))


def test_approval_and_ci_recheck_current_head(monkeypatch):
    states = iter([
        {"state": "OPEN", "reviewDecision": "APPROVED", "isDraft": False, "headRefOid": SHA},
        {"state": "OPEN", "reviewDecision": "APPROVED", "isDraft": False, "headRefOid": "new"},
    ])

    async def pr_state(binary, url):
        return next(states)

    async def workflow_passed(binary, url, sha, condition):
        return True

    monkeypatch.setattr(ping, "pr_state", pr_state)
    monkeypatch.setattr(ping, "workflow_passed", workflow_passed)
    assert not asyncio.run(ping.ready("gh", [["approved", PR], ["ci", PR]]))


def test_active_watches_excludes_sent_and_cancelled():
    import json

    from tg_inbox.db import DB

    db = DB(":memory:")
    with db.conn:
        db.conn.executemany(
            "INSERT INTO ping_watches (message, conditions, status) VALUES (?, ?, ?)",
            [("<готово>", json.dumps([["approved", PR]]), status) for status in ("pending", "sent", "cancelled")],
        )
    watches = ping.active_watches(db)
    assert [(watch["id"], watch["conditions"][0]["url"]) for watch in watches] == [(1, PR)]
    assert "&lt;готово&gt;" in ping.watch_text(watches[0])
