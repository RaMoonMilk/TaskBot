import asyncio
import html
import logging
import os
import time
from datetime import datetime

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    BotCommand,
    BotCommandScopeChat,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    MessageOriginChannel,
    MessageOriginChat,
    MessageOriginHiddenUser,
    MessageOriginUser,
)

from . import brain, collector, links, onboarding, ping, quick_links
from .config import DEFAULT_PROJECT, Config
from .db import DB
from .orca import Orca, OrcaError, group_repos

log = logging.getLogger(__name__)

HELP = (
    "Пересылай в топик проекта сообщения с задачами — можно сразу пачкой. Я соберу их в список этого проекта: "
    "новое добавлю, уточнения допишу в существующую задачу, сделанное закрою.\n\n"
    "Можно писать и самому: «2 сделал», «это не задача», «объедини 2 и 3», «добавь: …».\n\n"
    "/tasks — что на повестке\n/done — последние закрытые\n/retry — повторить разбор, если он упал\n"
    "/project имя — завести топик проекта"
)
OUTSIDE_TOPIC = "Это не топик проекта, я не знаю, куда это записать. Перешли в топик: {}"
NUDGE_EVERY_SEC = 30  # пачка пересылок вне топика — одно напоминание, а не по штуке на сообщение

MEDIA_KINDS = {
    "photo": "фото",
    "document": "файл",
    "video": "видео",
    "voice": "голосовое",
    "video_note": "кружок",
    "audio": "аудио",
    "sticker": "стикер",
}


def origin_author(message: Message) -> tuple[str, int]:
    """Автор и время исходного сообщения для пересылки."""
    origin = message.forward_origin
    if isinstance(origin, MessageOriginUser):
        name = origin.sender_user.full_name
    elif isinstance(origin, MessageOriginHiddenUser):
        name = origin.sender_user_name
    elif isinstance(origin, MessageOriginChat):
        name = origin.sender_chat.title or "чат"
    elif isinstance(origin, MessageOriginChannel):
        name = origin.chat.title or "канал"
    else:
        name = "?"
    return name, int(origin.date.timestamp())


def message_text(message: Message) -> str:
    text = message.text or message.caption or ""
    media = [label for kind, label in MEDIA_KINDS.items() if getattr(message, kind)]
    if media:
        text = f"[{', '.join(media)}] {text}".strip()
    return text


def button_label(task, limit: int = 14) -> str:
    """Короткое имя задачи для кнопки: номер карточки или начало названия."""
    keys = links.card_keys(links.task_text(task))
    if keys:
        return keys[0].split("-", 1)[1]
    title = task["title"]
    if len(title) <= limit:
        return title
    cut = title[:limit].rsplit(" ", 1)[0] or title[:limit]
    return cut + "…"


def render_tasks(tasks, link_html) -> tuple[str, InlineKeyboardMarkup | None]:
    if not tasks:
        return "📋 Задач нет 🎉", None
    lines = [f"📋 <b>На повестке ({len(tasks)})</b>", ""]
    rows = []
    for t in tasks:
        due = f" · <i>{html.escape(t['due'])}</i>" if t["due"] else ""
        lines.append(f"<b>#{t['id']}</b> {html.escape(t['title'])}{due}")
        if t["details"]:
            details = t["details"] if len(t["details"]) <= 300 else t["details"][:300] + "…"
            lines.append(f"<blockquote>{html.escape(details)}</blockquote>")
        task_links = link_html(t)
        if task_links:
            lines.append(task_links)
        rows.append([
            InlineKeyboardButton(text=f"✅ Сделал {button_label(t)}", callback_data=f"t:done:{t['id']}"),
            InlineKeyboardButton(text=f"🗑 Убрать {button_label(t)}", callback_data=f"t:dropped:{t['id']}"),
        ])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


class App:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.db = DB(cfg.data_dir / "tg-inbox.db")
        # Превью ссылок выключены: в списке задач их много, карточки-превью только мешают
        self.bot = Bot(cfg.token, default=DefaultBotProperties(parse_mode="HTML", link_preview_is_disabled=True))
        self.prs = links.OpenPRs(cfg.gh_bin, cfg.pr_search)
        self.gh = collector.GitHub(cfg.gh_bin, cfg.gh_owner, cfg.pr_search)
        self.orca = Orca(os.environ.get("ORCA_BIN", "/usr/local/bin/orca"))
        self.dp = Dispatcher()
        self.router = Router()
        self._timers: dict[str, asyncio.Task] = {}  # у каждого проекта своя пачка
        self._nudged_at = 0.0
        self._lock = asyncio.Lock()
        self._register()

    # --- хендлеры ---
    def _register(self) -> None:
        r = self.router
        # Всё, что не от владельца в личке, молча игнорируем
        r.message.filter(F.chat.type == "private", F.from_user.id == self.cfg.owner_id)
        r.callback_query.filter(F.from_user.id == self.cfg.owner_id)

        r.message.register(self.on_help, CommandStart())
        r.message.register(self.on_help, Command("help"))
        r.message.register(self.on_tasks, Command("tasks"))
        r.message.register(self.on_pings, Command("pings"))
        r.message.register(self.on_done, Command("done"))
        r.message.register(self.on_retry, Command("retry"))
        r.message.register(self.on_project, Command("project"))
        r.message.register(self.on_message)
        r.callback_query.register(self.on_task_button, F.data.startswith("t:"))
        self.dp.include_router(r)

    async def on_help(self, message: Message) -> None:
        await message.answer(HELP)

    def message_project(self, message: Message) -> str | None:
        """До создания топиков сообщения идут во входящие. Затем проект определяется по топику."""
        if not self.db.topics():
            return DEFAULT_PROJECT
        return self.db.topic_project(message.message_thread_id)

    def topic_names(self) -> str:
        return ", ".join(html.escape(topic["project"]) for topic in self.db.topics())

    async def send(self, project: str, text: str, **kw) -> None:
        await self.bot.send_message(self.cfg.owner_id, text, message_thread_id=self.db.project_topic(project), **kw)

    async def render_open(self, project: str) -> tuple[str, InlineKeyboardMarkup | None]:
        prs = await self.prs.get(project)
        return render_tasks(self.db.open_tasks(project), lambda t: self.link_html(t, prs))

    def link_html(self, task, open_prs: list[dict]) -> str:
        return links.render_html(links.build_links(
            task, self.db.task_prs(task["id"]), self.db.card_urls(), self.cfg.card_url, open_prs
        ))

    async def on_pings(self, message: Message) -> None:
        watches = ping.active_watches(self.db)
        await message.answer(f"Активные пинги · {len(watches)}" if watches else "Активных пингов нет")
        batch = ""
        for watch in watches:
            block = ping.watch_text(watch)
            if batch and len(batch) + len(block) + 2 > 3500:
                await message.answer(batch)
                batch = ""
            batch = f"{batch}\n\n{block}" if batch else block
        if batch:
            await message.answer(batch)

    async def on_tasks(self, message: Message) -> None:
        project = self.message_project(message)
        if project is None:
            await message.answer(OUTSIDE_TOPIC.format(self.topic_names()))
            return
        text, kb = await self.render_open(project)
        await message.answer(text, reply_markup=kb)

    async def on_done(self, message: Message) -> None:
        project = self.message_project(message)
        if project is None:
            await message.answer(OUTSIDE_TOPIC.format(self.topic_names()))
            return
        tasks = self.db.closed_tasks(project=project)
        if not tasks:
            await message.answer("Закрытых задач пока нет")
            return
        lines = ["<b>Последние закрытые</b>", ""]
        for t in tasks:
            mark = "✅" if t["status"] == "done" else "🗑"
            when = datetime.fromtimestamp(t["closed_at"]).strftime("%d.%m")
            lines.append(f"{mark} #{t['id']} {html.escape(t['title'])} · {when}")
        await message.answer("\n".join(lines))

    async def on_retry(self, message: Message) -> None:
        # Вне топика повторяем всё: упавший разбор виден в своём топике, но повторить можно откуда угодно
        project = self.message_project(message)
        if not self.db.pending_messages(project):
            await message.answer("Неразобранных сообщений нет")
            return
        await self.process(project)

    async def on_project(self, message: Message, command: CommandObject) -> None:
        name = (command.args or "").strip()
        known = {DEFAULT_PROJECT, *onboarding.folders(self.db)}
        if name not in known:
            try:
                known.update(group_repos(await self.orca.worktrees()))
            except (OrcaError, OSError):
                log.debug("Список проектов Orca недоступен", exc_info=True)
        if name not in known:
            choices = ", ".join(html.escape(project) for project in sorted(known))
            await message.answer(f"Выбери проект. <code>/project имя</code>\n{choices}")
            return
        if self.db.project_topic(name):
            await message.answer(f"Топик проекта {html.escape(name)} уже есть")
            return
        try:
            topic = await self.bot.create_forum_topic(self.cfg.owner_id, name)
        except TelegramBadRequest as e:
            await message.answer(f"Telegram не создал топик: {html.escape(e.message)}\nВключён ли Threaded mode в BotFather?")
            return
        self.db.set_topic(name, topic.message_thread_id)
        await self.send(name, f"Топик проекта <b>{html.escape(name)}</b>. Всё, что пришлёшь сюда, пойдёт в этот проект.")

    async def on_message(self, message: Message) -> None:
        ping_thread = self.db.get_setting(ping.TOPIC_KEY)
        if ping_thread and message.message_thread_id == int(ping_thread):
            return
        # The router restricts this handler to private messages from the owner.
        if not message.forward_origin and message.text and (command := quick_links.command(message.text)):
            with self.db.conn:
                self.db.conn.execute("BEGIN IMMEDIATE")
                reply = quick_links.apply(self.db, *command)
            for start in range(0, len(reply), 4000):
                await message.answer(reply[start:start + 4000], parse_mode=None)
            return
        project = self.message_project(message)
        if project is None:
            if time.monotonic() - self._nudged_at > NUDGE_EVERY_SEC:
                self._nudged_at = time.monotonic()
                await message.answer(OUTSIDE_TOPIC.format(self.topic_names()))
            return
        if message.forward_origin:
            author, date = origin_author(message)
            is_owner = False
        else:
            author, date, is_owner = "владелец", int(message.date.timestamp()), True
        text = message_text(message)
        if not text:
            return
        self.db.add_message(author, text, date, is_owner, project)
        log.info("сообщение сохранено (forward=%s, проект=%s)", not is_owner, project)
        # Пачка: ждём, пока догрузятся остальные пересланные сообщения
        timer = self._timers.get(project)
        if timer and not timer.done():
            timer.cancel()
        self._timers[project] = asyncio.create_task(self._process_later(project))

    async def on_task_button(self, cb: CallbackQuery) -> None:
        _, status, task_id = cb.data.split(":")
        task = self.db.get_task(int(task_id))
        if task is None or status not in ("done", "dropped"):
            await cb.answer("Нет такой задачи")
            return
        self.db.set_status(task["id"], status)
        await cb.answer(("✅ " if status == "done" else "🗑 ") + task["title"][:180])
        text, kb = await self.render_open(task["project"])
        await cb.message.edit_text(text, reply_markup=kb)

    # --- разбор ---
    async def _process_later(self, project: str) -> None:
        try:
            await asyncio.sleep(self.cfg.batch_delay_sec)
        except asyncio.CancelledError:
            return
        await self.process(project)

    async def process(self, project: str | None = None) -> None:
        """Разбирает пачки проектов по очереди; без проекта — всех, где есть неразобранное."""
        async with self._lock:
            pending = dict.fromkeys(m["project"] for m in self.db.pending_messages(project))
            for name in pending:
                await self._process_project(name)

    async def _process_project(self, project: str) -> None:
        messages = self.db.pending_messages(project)
        await self.bot.send_chat_action(self.cfg.owner_id, "typing", message_thread_id=self.db.project_topic(project))
        prompt = brain.render_prompt(self.db.open_tasks(project), messages, project)
        try:
            ops = await brain.ask_codex(
                prompt, self.cfg.codex_bin, self.cfg.codex_model
            )
        except Exception as e:
            log.exception("разбор упал")
            await self.send(
                project,
                f"⚠️ Не смог разобрать: {html.escape(str(e))}\n"
                "Сообщения сохранены — /retry или перешли ещё что-нибудь.",
            )
            return
        report = brain.apply_ops(self.db, ops, project)
        self.db.mark_processed([m["id"] for m in messages])
        try:
            # Сразу подтягиваем карточки и PR, упомянутые в новых/обновлённых задачах
            await collector.collect(self.db, sorted({task_id for _, task_id in report}), self.gh)
        except Exception:
            log.exception("сбор ссылок после разбора")
        log.info("%s: разобрано сообщений: %d, операций: %d", project, len(messages), len(ops))
        prs = await self.prs.get(project)
        out = []
        for line, task_id in report:
            out.append(html.escape(line))
            task = self.db.get_task(task_id)
            task_links = self.link_html(task, prs)
            if task_links and task["status"] == "open":
                out.append(task_links)
        text = "\n".join(out) if out else "🤷 Задач тут не нашёл"
        await self.send(project, text + "\n\n/tasks — весь список")

    # --- утренняя сводка ---
    async def digest_loop(self) -> None:
        while True:
            try:
                now = datetime.now()
                today = now.strftime("%Y-%m-%d")
                if now.hour >= self.cfg.digest_hour and self.db.get_setting("last_digest") != today:
                    await self.send_digest()
                    self.db.set_setting("last_digest", today)
            except Exception:
                log.exception("сводка упала")
            await asyncio.sleep(60)

    async def send_digest(self) -> None:
        for project in [t["project"] for t in self.db.topics()] or [DEFAULT_PROJECT]:
            try:
                await self.send_project_digest(project)
            except Exception:
                # Удалённый топик не должен лишать сводки остальные проекты
                log.exception("сводка проекта %s упала", project)

    async def send_project_digest(self, project: str) -> None:
        tasks = self.db.open_tasks(project)
        closed = self.db.closed_since(int(time.time()) - 24 * 3600, project)
        if not tasks and not closed:
            return
        text, kb = await self.render_open(project)
        if closed:
            text += "\n\n✅ <b>Закрыто за сутки:</b>\n" + "\n".join(
                f"#{t['id']} {html.escape(t['title'])}" for t in closed
            )
        await self.send(project, "☀️ Доброе утро\n\n" + text, reply_markup=kb)

    async def run(self) -> None:
        await quick_links.remember_telegram(self.db, self.bot, self.cfg.token)
        await self.bot.set_my_commands(
            [
                BotCommand(command="tasks", description="Что на повестке"),
                BotCommand(command="pings", description="Активные наблюдения"),
                BotCommand(command="done", description="Последние закрытые"),
                BotCommand(command="retry", description="Повторить разбор"),
                BotCommand(command="project", description="Завести топик проекта"),
                BotCommand(command="help", description="Как пользоваться"),
            ],
            scope=BotCommandScopeChat(chat_id=self.cfg.owner_id),
        )
        background = [asyncio.create_task(coro) for coro in (
            self.digest_loop(), ping.ping_loop(self.bot, self.cfg, self.db),
        )]
        try:
            # drop_pending_updates не ставим: после сна мака бот заберёт накопившееся
            await self.dp.start_polling(self.bot, allowed_updates=["message", "callback_query"])
        finally:
            for task in background:
                task.cancel()
            await asyncio.gather(*background, return_exceptions=True)
