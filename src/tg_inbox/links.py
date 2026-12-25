"""Ссылки на карточки и открытые PR на GitHub."""

import asyncio
import html
import json
import logging
import re
import time
from collections.abc import Collection

log = logging.getLogger(__name__)

CARD_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,15}-\d+)\b")
CARD_URL_RE = re.compile(
    r"""https://[^\s/<>"']+/(?:[^\s<>"']*/)?card/([A-Z][A-Z0-9]{1,15}-\d+|\d+)(?![\w/-])""",
    re.IGNORECASE,
)
PR_URL_RE = re.compile(
    r"https://github\.com/([a-z0-9][a-z0-9-]*)/([\w.-]+)/pull/([1-9][0-9]*)\b", re.IGNORECASE | re.ASCII,
)
PR_NUM_RE = re.compile(r"(?:\bPR\s*#?|pull/|#)(\d+)\b", re.IGNORECASE)

PRS_QUERY = """
query($q: String!) {
  search(query: $q, type: ISSUE, first: 50) {
    nodes { ... on PullRequest { number url title body headRefName repository { name } } }
  }
}
"""


def task_text(task) -> str:
    """Текст, по которому ищутся ключи карточек и PR: заголовок, детали и поле «карточка»."""
    card = task["card"] if "card" in task.keys() else ""
    return f"{task['title']}\n{task['details']}\n{card}"


def normalize_cards(text: str) -> str:
    return " ".join(url or key for key, url in card_refs(text, normalize=True).items())


def card_keys(text: str) -> list[str]:
    return list(dict.fromkeys(CARD_RE.findall(text)))


def card_refs(text: str, *, normalize: bool = False) -> dict[str, str]:
    """Ключи и явные ссылки на карточки. Числовой ID распознаём в URL карточки."""
    refs = {}
    pos = 0
    for match in CARD_URL_RE.finditer(text):
        before = text[pos:match.start()]
        for key in card_keys(before.upper() if normalize else before):
            refs.setdefault(key, "")
        refs[match.group(1).upper()] = match.group(0)
        pos = match.end()
    tail = text[pos:]
    for key in card_keys(tail.upper() if normalize else tail):
        refs.setdefault(key, "")
    return refs


def pr_ref(url: str) -> tuple[str, str, int] | None:
    match = PR_URL_RE.fullmatch(url)
    if not match or match[2] in {".", ".."}:
        return None
    return match[1].lower(), match[2].lower(), int(match[3])


def pr_numbers(text: str) -> set[int]:
    return {int(n) for n in PR_NUM_RE.findall(PR_URL_RE.sub("", text))}


def pr_card_key(pr: dict, keys: Collection[str]) -> str | None:
    """Карточка PR среди прикреплённых к задаче. Заголовок и ветка важнее ссылок из описания."""
    title_and_branch = f"{pr.get('title', '')} {pr.get('headRefName', '')}"
    refs = card_refs(title_and_branch, normalize=True) or card_refs(pr.get("body") or "", normalize=True)
    matches = refs.keys() & keys
    return next(iter(matches)) if len(matches) == 1 else None


def match_prs(text: str, prs: list[dict], *, keys: dict[str, str] | None = None) -> list[dict]:
    """Открытые PR, относящиеся к задаче: ключ карточки в ветке/заголовке/описании или номер PR в тексте."""
    if keys is None:
        keys = card_refs(text)
    numbers = pr_numbers(text)
    explicit = {pr_ref(match[0]) for match in PR_URL_RE.finditer(text)} - {None}
    found = []
    for pr in prs:
        haystack = f"{pr['headRefName']} {pr['title']} {pr.get('body') or ''}"
        if (pr["number"] in numbers or pr_ref(pr["url"]) in explicit
                or keys.keys() & card_refs(haystack, normalize=True).keys()):
            found.append(pr)
    return found


def task_links(text: str, prs: list[dict], card_url: str) -> list[dict]:
    """Ссылки задачи: [{label, url}] — карточки и открытые PR."""
    out = [{"label": k, "url": url or card_url.format(key=k)} for k, url in card_refs(text).items() if url or card_url]
    out += [
        {"label": f"PR {pr['repository']['name']}#{pr['number']}", "url": pr["url"]}
        for pr in match_prs(text, prs)
    ]
    return out


STATE_MARK = {"OPEN": "🟢", "MERGED": "🟣", "CLOSED": "⚫"}


def build_links(task, stored_prs, card_urls: dict[str, str], template: str, open_prs: list[dict]) -> list[dict]:
    """Ссылки задачи для показа: карточки (по реальному адресу, иначе по шаблону), сохранённые PR
    со статусом и ещё не сохранённые открытые PR, совпавшие по ключу."""
    text = task_text(task)
    refs = card_refs(task["card"], normalize=True)
    if not refs:
        refs = {key: url for key, url in card_refs(text).items() if url}
    out = []
    for key, url in refs.items():
        url = url or card_urls.get(f"{task['project']}:{key}") or card_urls.get(key)
        if not url and template:
            url = template.format(key=key)
        if url:
            out.append({"label": key, "url": url, "state": "", "kind": "card", "card_key": key})
    seen = set()
    for row in stored_prs:
        p = dict(row)
        seen.add(pr_ref(p["url"]) or p["url"])
        key = p.get("card_key")
        if key is None:
            key = pr_card_key(p, refs)
        out.append({"label": f"PR {p['repo'].rsplit('/', 1)[-1]}#{p['number']}", "url": p["url"], "state": p["state"],
                    "card_key": key if key in refs else None})
    for pr in match_prs(text, open_prs, keys=refs):
        if (pr_ref(pr["url"]) or pr["url"]) not in seen:
            out.append({"label": f"PR {pr['repository']['name']}#{pr['number']}", "url": pr["url"],
                        "state": "OPEN", "card_key": pr_card_key(pr, refs)})
    return out


def render_html(items: list[dict]) -> str:
    parts = [
        f'<a href="{html.escape(i["url"])}">{html.escape(i["label"])}</a>'
        + (f" {STATE_MARK[i['state']]}" if i.get("state") in STATE_MARK else "")
        for i in items
    ]
    return "🔗 " + " · ".join(parts) if parts else ""


def render_links(text: str, prs: list[dict], card_url: str) -> str:
    """HTML-строка ссылок для задачи или пустая строка."""
    parts = [
        f'<a href="{html.escape(link["url"])}">{html.escape(link["label"])}</a>'
        for link in task_links(text, prs, card_url)
    ]
    return "🔗 " + " · ".join(parts) if parts else ""


class OpenPRs:
    """Открытые PR проекта, кеш на несколько минут, чтобы не дёргать gh на каждый /tasks."""

    def __init__(self, gh_bin: str, searches: dict[str, str], ttl: float = 300):
        self.gh_bin = gh_bin
        self.searches = searches  # проект → запрос GitHub
        self.ttl = ttl
        self._cache: dict[str, list[dict]] = {}
        self._at: dict[str, float] = {}

    async def get(self, project: str) -> list[dict]:
        search = self.searches.get(project)
        if search is None:
            return []
        if project in self._at and time.monotonic() - self._at[project] < self.ttl:
            return self._cache[project]
        try:
            self._cache[project] = await self._fetch(search, self.gh_bin)
        except Exception:
            # Без PR-ссылок бот всё равно работает — не валим ответ
            log.exception("не удалось получить открытые PR проекта %s", project)
            self._cache.setdefault(project, [])
        self._at[project] = time.monotonic()
        return self._cache[project]

    async def _fetch(self, search: str, binary: str) -> list[dict]:
        proc = await asyncio.create_subprocess_exec(
            binary, "api", "graphql",
            "-f", f"query={PRS_QUERY}",
            "-f", f"q={search}",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(), 30)
        except TimeoutError:
            proc.kill()
            raise RuntimeError("gh не ответил вовремя")
        if proc.returncode != 0:
            raise RuntimeError(f"gh exit {proc.returncode}: {err.decode(errors='replace')[:300]}")
        nodes = json.loads(out)["data"]["search"]["nodes"]
        return [n for n in nodes if n]
