"""Самостоятельная HTML-страница с содержимым задачи."""

import re
from html import escape
from sqlite3 import Row
from urllib.parse import urlsplit

from aiohttp import web

URL_IN_TEXT = re.compile(r"""(?<![\w:/])https?://[^\s<>"'`]+""", re.IGNORECASE)
INVALID_URL_CHARACTER = re.compile(r"[\\\s\x00-\x1f\x7f]")
BRACKETS = {")": "(", "]": "[", "}": "{"}
TASK_STATES = {"open": "Открыта", "done": "Выполнена", "dropped": "Отменена"}
PR_STATES = {"OPEN": "Открыт", "MERGED": "Слит", "CLOSED": "Закрыт"}

DOCUMENT_HEADERS = {
    "Content-Security-Policy": (
        "sandbox; default-src 'none'; script-src 'none'; style-src 'unsafe-inline'; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
    ),
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}

STYLES = """
* { box-sizing: border-box; }
body {
    margin: 0;
    font: 500 1.125rem/1.6 system-ui, -apple-system, sans-serif;
}
.page {
    --light-background: #f4f5f1;
    --light-paper: #fff;
    --light-ink: #192523;
    --light-muted: #52605c;
    --light-border: #d6dfd9;
    --light-accent: #0d6254;
    --light-tint: #e4f3eb;
    --dark-background: #1d1e20;
    --dark-paper: #262729;
    --dark-ink: #f1f0ee;
    --dark-muted: #bebfbe;
    --dark-border: #484a4c;
    --dark-accent: #d4eee1;
    --dark-tint: #353e3b;
    color-scheme: light;
    --background: var(--light-background);
    --paper: var(--light-paper);
    --ink: var(--light-ink);
    --muted: var(--light-muted);
    --border: var(--light-border);
    --accent: var(--light-accent);
    --tint: var(--light-tint);
    min-height: 100vh;
    background: var(--background);
    color: var(--ink);
    padding: clamp(.85rem, 3.5vw, 3rem);
    overflow-wrap: anywhere;
}
@media (prefers-color-scheme: dark) {
    .page:not(:has(#theme-light:checked)) {
        color-scheme: dark;
        --background: var(--dark-background);
        --paper: var(--dark-paper);
        --ink: var(--dark-ink);
        --muted: var(--dark-muted);
        --border: var(--dark-border);
        --accent: var(--dark-accent);
        --tint: var(--dark-tint);
    }
}
.page:has(#theme-dark:checked) {
    color-scheme: dark;
    --background: var(--dark-background);
    --paper: var(--dark-paper);
    --ink: var(--dark-ink);
    --muted: var(--dark-muted);
    --border: var(--dark-border);
    --accent: var(--dark-accent);
    --tint: var(--dark-tint);
}
main { max-width: 58rem; margin-inline: auto; }
.toolbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: .5rem 1rem;
    flex-wrap: wrap;
    margin-block-end: 1rem;
}
.task-id {
    color: var(--accent);
    font-size: .9rem;
    font-weight: 700;
    font-variant-numeric: tabular-nums;
}
.theme {
    display: flex;
    flex-wrap: wrap;
    border: 1px solid var(--border);
    background: var(--paper);
    border-radius: 1rem;
    margin: 0;
    min-inline-size: 0;
    padding: .2rem;
}
.theme input {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
}
.theme label {
    cursor: pointer;
    padding: .35rem .55rem;
    border-radius: .8rem;
    font-size: .84rem;
    color: var(--muted);
}
.theme input:checked + label { color: var(--accent); background: var(--tint); }
.theme input:focus-visible + label, a:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
}
article {
    border: 1px solid var(--border);
    border-radius: 1.35rem;
    background: var(--paper);
}
header, article section { padding: clamp(1.15rem, 4.2vw, 3rem); }
header { border-top: .28rem solid var(--accent); border-radius: 1.3rem 1.3rem 0 0; }
h1, h2, dl, dd, p { margin: 0; }
h1 { font-size: clamp(1.9rem, 5.4vw, 3.35rem); line-height: 1.12; letter-spacing: -.035em; }
h2 { font-size: 1.27rem; line-height: 1.25; margin-block-end: .9rem; }
dl {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 10rem), 1fr));
    gap: .8rem 1.35rem;
    margin-block-start: 1.5rem;
}
dt { color: var(--muted); font-size: .9rem; }
dd { font-weight: 650; }
article section { border-top: 1px solid var(--border); }
.description { white-space: pre-wrap; }
.empty { color: var(--muted); }
a { color: var(--accent); text-underline-offset: .18em; }
a:hover { text-decoration-thickness: .12em; }
ul {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 14rem), 1fr));
    gap: .55rem;
    padding: 0;
    margin: 0;
    list-style: none;
}
.resource {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: .4rem 1rem;
    flex-wrap: wrap;
    padding: .65rem .8rem;
    border-radius: .7rem;
    border: 1px solid var(--border);
}
.resource:hover { background: var(--tint); }
.resource small { color: var(--muted); font-size: .84rem; }
"""


def _http_url(url: str) -> bool:
    if INVALID_URL_CHARACTER.search(url):
        return False
    try:
        parts = urlsplit(url)
        return parts.scheme in {"http", "https"} and bool(parts.hostname) and parts.username is None
    except ValueError:
        return False


def _description(details: str) -> str:
    def link(match: re.Match[str]) -> str:
        token = match[0]
        candidate = token.rstrip(".,;!?")
        excess = {end: candidate.count(end) - candidate.count(start) for end, start in BRACKETS.items()}
        end = len(candidate)
        while end and excess.get(candidate[end - 1], 0) > 0:
            end -= 1
            excess[candidate[end]] -= 1
        url = candidate[:end]
        if not _http_url(url):
            return escape(token)
        escaped_url = escape(url)
        return f'<a href="{escaped_url}">{escaped_url}</a>{escape(token[len(url):])}'

    parts = []
    start = 0
    for match in URL_IN_TEXT.finditer(details):
        parts.extend((escape(details[start:match.start()]), link(match)))
        start = match.end()
    parts.append(escape(details[start:]))
    return "".join(parts)


def _resources(heading: str, items: list[dict]) -> str:
    if not items:
        return ""
    entries = []
    for item in items:
        state = PR_STATES.get(item.get("state"))
        badge = f"<small>{state}</small>" if state else ""
        label = escape(item["label"])
        entries.append(
            f'<li><a class="resource" href="{escape(item["url"])}"><span>{label}</span>{badge}</a></li>'
        )
    return f'<section><h2>{heading}</h2><ul role="list">{"".join(entries)}</ul></section>'


def document(task: Row, links: list[dict], artifacts: list[dict]) -> web.Response:
    """Рендерит поля задачи и ссылки панели без доступа к файлам и сессиям."""
    task_id = task["id"]
    title = escape(task["title"])
    project = escape(task["project"] or "Без проекта")
    status = TASK_STATES.get(task["status"], "Неизвестен")
    due = escape(task["due"] or "Без срока")
    details = task["details"]
    description = (
        f'<p class="description">{_description(details)}</p>'
        if details.strip()
        else '<p class="empty">Описание не добавлено</p>'
    )

    cards, pull_requests = [], []
    for item in links:
        if _http_url(item["url"]):
            group = cards if item.get("kind") == "card" else pull_requests
            group.append(item)

    documents = [
        artifact for artifact in artifacts
        if type(artifact["id"]) is int and artifact["id"] > 0
        and artifact["url"] == f"/api/tasks/{task_id}/artifacts/{artifact['id']}"
    ]
    body = f"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>#{task_id} · {title}</title>
<style>{STYLES}</style>
</head>
<body>
<div class="page">
<main>
    <div class="toolbar">
        <span class="task-id">Задача #{task_id}</span>
        <fieldset class="theme" aria-label="Тема оформления">
            <input type="radio" name="theme" id="theme-auto" checked>
            <label for="theme-auto">Системная</label>
            <input type="radio" name="theme" id="theme-light">
            <label for="theme-light">Светлая</label>
            <input type="radio" name="theme" id="theme-dark">
            <label for="theme-dark">Тёмная</label>
        </fieldset>
    </div>
    <article>
        <header>
            <h1>{title}</h1>
            <dl>
                <div><dt>Проект</dt><dd>{project}</dd></div>
                <div><dt>Статус</dt><dd>{status}</dd></div>
                <div><dt>Срок</dt><dd>{due}</dd></div>
            </dl>
        </header>
        <section><h2>Описание</h2>{description}</section>
        {_resources("Карточки", cards)}
        {_resources("Пул-реквесты", pull_requests)}
        {_resources("HTML-документы", documents)}
    </article>
</main>
</div>
</body>
</html>"""
    return web.Response(text=body, content_type="text/html", charset="utf-8", headers=DOCUMENT_HEADERS)
