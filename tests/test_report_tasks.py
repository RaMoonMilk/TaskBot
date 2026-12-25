from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier


from tg_inbox.db import DB


REPORT = {
    "project": "demo-reports", "reportId": "00000000-0000-4000-8000-000000000003",
    "targetId": "demo.editor", "title": "Не сохраняются настройки",
}


def test_report_task_concurrent_connections_share_identity(tmp_path):
    path = tmp_path / "taskbot.sqlite3"
    db = DB(path)
    barrier = Barrier(2)

    def submit():
        connection = DB(path)
        with closing(connection.conn):
            barrier.wait(timeout=5)
            return connection.get_or_create_report_task(
                REPORT["project"], REPORT["reportId"], REPORT["targetId"], REPORT["title"],
            )["id"]

    with closing(db.conn), ThreadPoolExecutor(max_workers=2) as pool:
        ids = list(pool.map(lambda _: submit(), range(2)))
        assert ids == [1, 1]
        assert len(db.all_tasks()) == 1


def test_one_open_report_per_chat(tmp_path):
    db = DB(tmp_path / "inbox.sqlite")
    with closing(db.conn):
        sid = "00000000-0000-4000-8000-000000000000"
        first, second = [db.get_or_create_report_task("demo-reports", sid[:-1]+n, "demo.editor", n) for n in "12"]
        assert db.bind_report(first["id"], first["report_id"], sid, REPORT["project"])
        assert db.bind_report(first["id"], first["report_id"], sid, REPORT["project"])
        assert not db.bind_report(second["id"], second["report_id"], sid, REPORT["project"])
        db.set_status(first["id"], "done")
        assert db.bind_report(second["id"], second["report_id"], sid, REPORT["project"])
        assert db.get_task(first["id"])["session_id"] == db.get_task(second["id"])["session_id"] == sid
