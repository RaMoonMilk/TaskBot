import os
from unittest.mock import patch

import pytest

from tg_inbox import config


def test_telegram_uses_literal_local_pair(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    token = "123456:" + "a" * 32
    monkeypatch.setattr(config, "ENV_PATH", env)
    monkeypatch.setattr(config, "INSTANCE", "test-instance")
    monkeypatch.setattr(config, "SUPPORT", tmp_path / "data")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "999999:" + "b" * 32)
    monkeypatch.setenv("OWNER_USER_ID", "999")
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "inherited-data"))
    monkeypatch.setenv("WEB_PORT", "9000")
    monkeypatch.setenv("TASKBOT_PROJECT", "inherited")
    monkeypatch.setenv("GH_OWNER", "inherited")

    with pytest.raises(SystemExit, match="install --telegram"):
        config.load()
    env.write_text("TELEGRAM_BOT_TOKEN=${TELEGRAM_BOT_TOKEN}\nOWNER_USER_ID=123\n")
    assert (config.load(False).token, config.load(False).owner_id) == ("", 0)

    env.write_text(f"TELEGRAM_BOT_TOKEN={token}\nOWNER_USER_ID=123\nWEB_PORT=9001\n")
    with patch.dict(os.environ):
        config._configure_environment()
        cfg = config.load()
        assert (cfg.token, cfg.owner_id) == (token, 123)
        assert cfg.data_dir == config.SUPPORT
        assert cfg.gh_owner == ""
        assert os.environ["WEB_PORT"] == "9001"
        assert "TASKBOT_PROJECT" not in os.environ
        assert "TELEGRAM_BOT_TOKEN" not in os.environ
    assert not (tmp_path / "inherited-data").exists()


def test_runtime_rejects_env_symlink(tmp_path):
    env = tmp_path / ".env"
    other = tmp_path / "other.env"
    other.write_text("OWNER_USER_ID=123\n")
    env.symlink_to(other)
    with pytest.raises(OSError):
        config.read_local_env(env)
