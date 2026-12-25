import asyncio
import base64
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp.test_utils import TestClient, TestServer

from tg_inbox import chat_speech, task_chat
from tg_inbox.db import DB
from tg_inbox.web import Panel


@pytest.fixture
def panel(monkeypatch):
    panel = Panel.__new__(Panel)
    panel.cfg = SimpleNamespace(codex_bin="codex", codex_model="")
    panel.db = DB(":memory:")
    panel.repos = AsyncMock(return_value={})
    panel.collect = AsyncMock()
    stub = AsyncMock(return_value=json.dumps({"ops": [], "reply": "Ответ"}))
    monkeypatch.setattr(task_chat.brain, "ask_structured", stub)
    return panel, stub


def test_chat_api_retries_and_history(panel):
    p, stub = panel
    stub.return_value = json.dumps({
        "ops": [{"action": "create", "title": "Запись", "card": "DEMO-12"}],
        "reply": "Готово",
    })

    async def run():
        app = p.app()
        app.on_startup.clear()
        app.on_cleanup.clear()
        async with TestClient(TestServer(app)) as c:
            body = dict(project="demo", text="Создай задачу", request_id="request-1")
            first = await (await c.post("/api/chat", json=body)).json()
            assert first["tasks"][0]["title"] == "Запись"
            assert await (await c.post("/api/chat", json=body)).json() == first
            assert (await c.post("/api/chat", json={**body, "text": "другое"})).status == 400
            assert await (await c.get("/api/chat?project=demo")).json() == {"history": [first]}
            assert await (await c.get("/api/chat?project=other")).json() == {"history": []}
            tasks = p.db.open_tasks("demo")
            assert len(tasks) == stub.await_count == 1
            assert tasks[0]["card"] == "DEMO-12"

    asyncio.run(run())


def test_reject_foreign_update(panel):
    p, stub = panel
    ident = p.db.create_task("Private", "", "", "other")
    stub.return_value = json.dumps({"ops": [{"action": "update", "task_id": ident, "title": "Oops"}],
                                    "reply": "Ответ"})
    with pytest.raises(ValueError):
        asyncio.run(task_chat.answer(p.db, p.cfg, "demo", "измени задачу", "request-1"))
    assert p.db.get_task(ident)["title"] == "Private"
    assert "Private" not in stub.await_args.args[0]


def test_rollback_batch(panel, monkeypatch):
    p, stub = panel
    stub.return_value = json.dumps({"ops": [{"action": "create", "title": "A"},
                                            {"action": "create", "title": "B"}], "reply": "Ответ"})
    create = p.db.create_task

    def fail_second(title, *args):
        if title == "B":
            raise RuntimeError("test")
        return create(title, *args)

    monkeypatch.setattr(p.db, "create_task", fail_second)
    with pytest.raises(RuntimeError):
        asyncio.run(task_chat.answer(p.db, p.cfg, "demo", "добавь две задачи", "request-2"))
    assert not p.db.open_tasks("demo")
    assert not task_chat.history(p.db, "demo")


def test_audio_large_and_invalid(panel, monkeypatch):
    p, _ = panel
    monkeypatch.setattr(chat_speech, "transcribe", AsyncMock(return_value="Текст"))

    async def run():
        app = p.app()
        app.on_startup.clear()
        app.on_cleanup.clear()
        async with TestClient(TestServer(app)) as c:
            audio = base64.b64encode(bytes(1024**2)).decode()
            result = await c.post("/api/chat/audio", json={"audio": audio})
            assert await result.json() == {"text": "Текст"}
            assert (await c.post("/api/chat/audio", json={"audio": "!!"})).status == 400

    asyncio.run(run())


def photo(name):
    from io import BytesIO
    from PIL import Image

    data = BytesIO()
    Image.new("RGB", (16, 8), name).save(data, format="PNG")
    return "data:image/png;base64," + base64.b64encode(data.getvalue()).decode()


def test_chat_images(panel, tmp_path):
    from tg_inbox import chat_images

    p, stub = panel
    p.cfg.data_dir = tmp_path
    p.prs = SimpleNamespace(get=AsyncMock(return_value=[]))
    p.links_for = lambda *_: []
    stub.return_value = json.dumps({"ops": [{"action": "create", "title": "Фото"}], "reply": "Ок"})

    async def run():
        app = p.app()
        app.on_startup.clear()
        app.on_cleanup.clear()
        async with TestClient(TestServer(app)) as c:
            response = await c.get("/classic?project=demo&terminal=iterm", allow_redirects=False)
            assert response.status == 302 and response.headers["Location"] == "/?project=demo&terminal=iterm"
            body = dict(project="demo", text="", images=[photo("red"), photo("blue")], request_id="photo-001")
            first = await (await c.post("/api/chat", json=body)).json()
            assert first["text"] == "[Image #1] [Image #2]"
            assert first == await (await c.post("/api/chat", json=body)).json()
            assert stub.await_count == 1
            assert (await c.post("/api/chat", json={**body, "images": body["images"][::-1]})).status == 400
            assert task_chat.history(p.db, "demo") == [first]
            assert not task_chat.history(p.db, "other")
            task = p.db.get_task(1)
            assert chat_images.links(chat_images.task_images(p.db, task)) == first["images"]
            assert not chat_images.task_images(p.db, {**dict(task), "project": "other"})
            prompt = await p.task_prompt(task)
            for image, original, path in zip(first["images"], body["images"], stub.await_args.kwargs["images"], strict=True):
                result = await c.get(image["url"])
                assert result.status == 200
                assert await result.read() == base64.b64decode(original.split(",")[1])
                assert str(path) in prompt
            assert (await c.get("/api/chat/images/" + "0" * 40 + ".png")).status == 404

    asyncio.run(run())


def test_chat_image_failure_cleanup(panel, tmp_path):
    from tg_inbox import chat_images

    p, stub = panel
    p.cfg.data_dir = tmp_path
    stub.side_effect = RuntimeError("offline")
    images = chat_images.decode([photo("white")])
    with pytest.raises(RuntimeError):
        asyncio.run(task_chat.answer(p.db, p.cfg, "demo", "тест", "photo-002", images))
    assert not list((tmp_path / "chat-images").iterdir())
    assert not task_chat.history(p.db, "demo")
    for bad in [[photo("red")] * 7, ["data:image/png;base64,QUJD"], ["data:text/html;base64,QQ=="],
                [photo("red").replace("png", "jpeg")], ["file:///etc/hosts"]]:
        with pytest.raises(ValueError):
            chat_images.decode(bad)
