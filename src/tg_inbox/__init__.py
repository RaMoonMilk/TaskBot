import asyncio
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path


def main() -> None:
    from .bot import App
    from .config import load

    log_dir = Path.home() / "Library/Logs/TaskBot"
    log_dir.mkdir(parents=True, exist_ok=True)
    # Тексты сообщений и токен в лог не пишем — только события и ошибки
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[
            RotatingFileHandler(log_dir / "tg-inbox.log", maxBytes=5_000_000, backupCount=5),
            logging.StreamHandler(),
        ],
    )
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)
    asyncio.run(App(load()).run())
