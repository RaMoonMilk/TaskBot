import asyncio

from aiohttp.test_utils import TestClient, TestServer

from tg_inbox.db import DB
from tg_inbox.web import Panel


def test_artifact_routes_are_project_and_task_scoped(tmp_path):
    async def scenario():
        main = tmp_path / "project"
        main.mkdir()
        doc = main / "report.html"
        doc.write_text("<h1>Результат</h1>")
        outside = tmp_path / "private.html"
        outside.write_text("outside")
        panel = Panel.__new__(Panel)
        panel.db = DB(":memory:")
        first = panel.db.create_task("one", "", "")
        other = panel.db.create_task("two", "", "")
        async def task_tree(task):
            return None, {"path": str(main)}
        panel.task_tree = task_tree
        async def collect_loop(app):
            await asyncio.Event().wait()
        panel.collect_loop = collect_loop
        async with TestClient(TestServer(panel.app())) as client:
            post = f"/api/tasks/{first}/artifacts"
            resp = await client.post(post, json={"path": "report.html", "label": "Первый"})
            assert resp.status == 200
            artifact = await resp.json()
            update = await client.post(post, json={"path": str(doc), "label": "Итог"})
            assert await update.json() == {**artifact, "label": "Итог"}
            assert [panel.artifact_info(row)["label"] for row in panel.db.task_artifacts(first)] == ["Итог"]
            without_label = await client.post(post, json={"path": str(doc)})
            assert (await without_label.json())["label"] == "Итог"
            assert not panel.db.task_artifacts(other)
            new = await client.post(f"/api/tasks/{other}/artifacts", json={"path": "report.html"})
            assert (await new.json())["label"] == "report"
            viewed = await client.get(artifact["url"])
            assert await viewed.text() == doc.read_text()
            assert viewed.content_type == "text/html"
            csp = viewed.headers["Content-Security-Policy"]
            assert "sandbox allow-scripts;" in csp and "allow-same-origin" not in csp
            assert "default-src 'none'" in csp
            assert (await client.get(f"/api/tasks/{other}/artifacts/{artifact['id']}")).status == 404
            assert (await client.get(artifact["url"], headers={"Host": "example.org"})).status == 403
            for invalid in [outside, "../private.html", "readme.md"]:
                assert (await client.post(post, json={"path": str(invalid)})).status == 400
            doc.unlink()
            doc.symlink_to(outside)
            assert (await client.get(artifact["url"])).status == 404
            assert (await client.post(post, json={"path": str(doc)})).status == 400
            doc.unlink()
            assert (await client.get(artifact["url"])).status == 404

    asyncio.run(scenario())
