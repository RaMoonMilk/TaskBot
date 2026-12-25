import asyncio
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from tg_inbox import setup_session as setup


def test_explicit_setup_is_scoped_and_reuses_live_tab(tmp_path, monkeypatch):
    root = tmp_path / "task bot"
    root.mkdir()
    (root / "install").touch()
    monkeypatch.setattr(setup, "ROOT", root)
    panel = SimpleNamespace(cfg=SimpleNamespace(data_dir=tmp_path, codex_bin="/usr/bin/true"))
    terminal = AsyncMock(return_value="/dev/ttys001")
    monkeypatch.setattr(setup, "terminal", terminal)

    async def scenario():
        app = web.Application()
        setup.install(app, panel)
        async with TestClient(TestServer(app)) as client:
            path = "/api/setup/telegram"
            headers = {"Origin": str(client.make_url("/")).rstrip("/")}
            data = {"terminal": "terminal"}
            assert await (await client.get("/api/setup")).json() == {"telegram": False}
            assert (await client.post(path, json=data)).status == 403
            assert (await client.post("/api/setup/custom", headers=headers, json=data)).status == 404
            assert (await client.post(path, headers=headers, json=dict(data, prompt="other"))).status == 400
            terminal.assert_not_awaited()
            async def start():
                return await (await client.post(path, json=data, headers=headers)).json()
            assert (await start())["action"] == "opened"
            script = Path(terminal.await_args.args[1].split()[-1])
            try:
                assert script.stat().st_mode & 0o077 == 0
                content = script.read_text()
                assert "setup-telegram" in content and "setup-github" not in content
                assert "--telegram --no-open" in content
                assert (await start())["action"] == "focused"
                terminal.assert_awaited_with("focus", "/dev/ttys001")
                subprocess.run(["/bin/zsh", "-f", script], check=True, capture_output=True)
                assert not script.exists()
            finally:
                script.unlink(missing_ok=True)
            (root / ".env").write_text("TELEGRAM_BOT_TOKEN=123456:opaque_secret_synthetic_no_token\nOWNER_USER_ID=123\n")
            assert await (await client.get("/api/setup")).json() == {"telegram": True}
            assert (await start())["action"] == "opened"
            script = Path(terminal.await_args.args[1].split()[-1])
            try:
                assert "opaque_secret" not in script.read_text()
                assert "--telegram --no-open" not in script.read_text()
            finally:
                script.unlink(missing_ok=True)
    asyncio.run(scenario())


def test_all_setup_modules_can_render(monkeypatch):
    monkeypatch.setattr(setup, "paired", lambda: True)
    for topic in setup.TOPICS:
        assert f"name: setup-{topic}" in setup.prompt(topic)
