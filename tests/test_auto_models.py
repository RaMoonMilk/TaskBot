import asyncio
import json
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from tg_inbox import auto_models
from tg_inbox.db import DB


def test_defaults_save_and_reset(tmp_path):
    panel = SimpleNamespace(db=DB(tmp_path / "tasks.db"), cfg=SimpleNamespace())
    app = web.Application()
    auto_models.install(app, panel)

    async def scenario():
        async with TestClient(TestServer(app)) as client:
            path = "/api/auto-models"
            origin = {"Origin": str(client.make_url("/")).rstrip("/")}
            defaults = await (await client.get(path)).json()
            assert defaults["session"] == defaults["agent"] == "gpt-6.3-astra"
            assert defaults["sessionEffort"] == defaults["agentEffort"] == "medium"
            change = dict(project="demo",session="gpt-6.2-sol",sessionEffort="high",
                          agent="gpt-6.1-terra",agentEffort="low")
            assert (await client.post(path,json=change)).status == 403
            for bad in ({"session":"--config"}, {"agentEffort":"invalid"}, {"other":False}):
                assert (await client.post(path,json=change | bad,headers=origin)).status == 400
            assert (await client.post(path,json=change,headers=origin)).status == 200
            assert auto_models.session(panel,"other") == ("gpt-6.2-sol","high")
            rule = auto_models.guidance(panel,"other")
            assert "gpt-6.1-terra" in rule and "low" in rule
            assert "в браузере веди в основной сессии" in rule
            assert "уже согласованные действия" in rule and "обязательные подтверждения" in rule
            assert "остановись перед каждым мержем PR, релизом" in rule
            assert "Не подтверждай за человека" in rule and "всем сабагентам" in rule
            assert rule in auto_models.resume(panel.db, "sid", "", rule)
            panel.db.set_setting("agent-model.sid",rule)
            assert auto_models.resume(panel.db,"sid","",rule) == ""
            panel.cfg.session_projects = {"special": ("custom","low")}
            assert (await client.post(path,json=change | {"project":"special"},headers=origin)).status == 200
            assert auto_models.session(panel,"special") == ("gpt-6.2-sol","high")
            await client.post(path,json={"project":"special","reset":True},headers=origin)
            assert auto_models.session(panel,"special") == ("custom","low")
            result = await client.post(path,json={"project":"","reset":True},headers=origin)
            assert await result.json() == defaults
    asyncio.run(scenario())
    panel.db.conn.close()

def test_local_model_catalog(monkeypatch, tmp_path):
    monkeypatch.setattr(auto_models.sessions, "CODEX_HOME", tmp_path)
    path = tmp_path / "models_cache.json"
    assert "persistent" in auto_models.catalog()["gpt-6.3-astra"]
    item = dict(slug="new-model",visibility="list",supported_reasoning_levels=[{"effort":"high"}])
    path.write_text(json.dumps({"models":[item,item | {"slug":"private","visibility":"hide"}]}))
    assert auto_models.catalog() == {"new-model": ("high",)}
    path.write_text("broken")
    assert auto_models.catalog() == auto_models.FALLBACK
