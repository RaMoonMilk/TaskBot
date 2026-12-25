"""Сбор ссылок задачи: карточки и PR из текста задачи, сессии её агента и GitHub.

Без LLM: регулярки по тексту + проверка PR через GitHub (ключ карточки должен быть в ветке, заголовке
или описании PR — так отсекаются чужие PR, которые просто упоминались в сессии).
"""

import asyncio
import json
import logging
import re
from collections import Counter

from . import links, sessions
from .db import DB

log = logging.getLogger(__name__)

PR_URL_RE = links.PR_URL_RE
# Главная карточка сессии: упоминается минимум в столько раз чаще следующей
DOMINANCE = 3


def session_text(session_id: str | None) -> str:
    if not session_id:
        return ""
    path = sessions.codex_thread(session_id) or sessions.claude_file(session_id)
    if path and path.is_file():
        try:
            return path.read_text(errors="replace")
        except OSError:
            log.warning("не прочитать сессию %s", session_id)
    return ""


def scan(text: str, owner: str) -> dict:
    """Что нашлось в тексте: адреса карточек, частоты ключей, упомянутые PR организации."""
    card_urls: dict[str, Counter] = {}
    for m in links.CARD_URL_RE.finditer(text):
        card_urls.setdefault(m.group(1).upper(), Counter())[m.group(0)] += 1
    # Учитываем префиксы, подтверждённые адресами карточек.
    prefixes = {k.split("-")[0] for k in card_urls}
    keys = Counter(k for k in links.CARD_RE.findall(text) if k.split("-")[0] in prefixes)
    prs = {(repo, int(n)) for o, repo, n in PR_URL_RE.findall(text) if o.lower() == owner.lower()}
    return {"card_urls": card_urls, "keys": keys, "prs": prs}


def dominant_key(keys: Counter) -> str | None:
    top = keys.most_common(2)
    if not top:
        return None
    if len(top) == 1 or top[0][1] >= DOMINANCE * top[1][1]:
        return top[0][0]
    return None


class GitHub:
    def __init__(self, gh_bin: str, owner: str, searches: dict[str, str] | None = None):
        self.gh_bin = gh_bin
        self.owner = owner
        self.searches = searches or {}

    async def graphql(self, query: str, **variables) -> dict:
        args = [self.gh_bin, "api", "graphql", "-f", f"query={query}"]
        for k, v in variables.items():
            args += ["-f", f"{k}={v}"]
        proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        try:
            out, err = await asyncio.wait_for(proc.communicate(), 60)
        except TimeoutError:
            proc.kill()
            raise RuntimeError("gh не ответил вовремя")
        if proc.returncode != 0 and out:
            try:
                data = json.loads(out).get("data")
            except (ValueError, AttributeError):
                data = None
            if data and any(data.values()):
                log.warning("GitHub вернул неполные данные для %s", self.owner)
                return data
        if proc.returncode != 0:
            raise RuntimeError(f"gh exit {proc.returncode}: {err.decode(errors='replace')[:300]}")
        return json.loads(out)["data"]

    async def prs(self, refs: set[tuple[str, int]]) -> list[dict]:
        """Данные PR по (repo, number) одним запросом."""
        if not refs:
            return []
        result = []
        ordered = sorted(refs)
        for start in range(0, len(ordered), 40):
            try:
                result.extend(await self._batch(ordered[start:start + 40]))
            except (RuntimeError, OSError, ValueError):
                log.exception("Не удалось обновить часть PR %s", self.owner)
        return result

    async def _batch(self, refs) -> list[dict]:
        parts = [
            f"p{i}: repository(owner: {json.dumps(self.owner)}, name: {json.dumps(repo)}) "
            f"{{ pullRequest(number: {n}) {{ number url title body headRefName state repository {{ name }} }} }}"
            for i, (repo, n) in enumerate(refs)
            if re.fullmatch(r"[\w.-]+", repo)
        ]
        if not parts:
            return []
        data = await self.graphql("query { " + " ".join(parts) + " }")
        return [v["pullRequest"] for v in data.values() if v and v.get("pullRequest")]

    async def my_prs(self, search: str | None = None) -> list[dict]:
        """Результаты поиска проекта, включая закрытые и смерженные PR."""
        if search is None:
            if not self.owner:
                return []
            search = f"is:pr author:@me org:{self.owner}"
        search = " ".join(term for term in search.split() if term.lower() not in {"is:open", "state:open"})
        if not re.search(r"\bsort:", search):
            search += " sort:updated-desc"
        q = """query($q: String!) { search(query: $q, type: ISSUE, first: 100) {
          nodes { ... on PullRequest { number url title body headRefName state repository { name } } } } }"""
        data = await self.graphql(q, q=search)
        return [n for n in (data.get("search") or {}).get("nodes", []) if n]


def pr_row(pr: dict, card_key: str, repo: str) -> dict:
    return {"repo": repo, "number": pr["number"], "url": pr["url"],
            "title": pr["title"], "state": pr["state"], "card_key": card_key}


def belongs(pr: dict, keys: list[str]) -> bool:
    hay = f"{pr['headRefName']} {pr['title']} {pr.get('body') or ''}"
    refs = links.card_refs(hay, normalize=True)
    return any(k in refs for k in keys)


def pr_refs(text: str) -> set[tuple[str, str, int]]:
    return {ref for match in PR_URL_RE.finditer(text) if (ref := links.pr_ref(match[0]))}


async def fetch_prs(gh: GitHub, refs: set[tuple[str, str, int]]) -> dict[tuple[str, str, int], dict]:
    by_owner = {}
    for owner, repo, number in refs:
        by_owner.setdefault(owner, set()).add((repo, number))
    found = {}
    for owner, owner_refs in by_owner.items():
        client = gh if owner == gh.owner.lower() else GitHub(gh.gh_bin, owner)
        prs = await client.prs(owner_refs)
        found.update((ref, pr) for pr in prs if (ref := links.pr_ref(pr["url"])) in refs)
    return found


async def search_prs(gh: GitHub, project: str) -> dict[tuple[str, str, int], dict]:
    searches = getattr(gh, "searches", {})
    search = searches.get(project)
    try:
        if search:
            prs = await gh.my_prs(search)
        elif not searches and gh.owner:
            prs = await gh.my_prs()
        else:
            return {}
    except (RuntimeError, OSError, ValueError):
        log.exception("Поиск PR недоступен для проекта %s, проверяю прямые ссылки", project)
        return {}
    return {ref: pr for pr in prs if (ref := links.pr_ref(pr["url"])) and ref[2] == pr["number"]}


async def collect(db: DB, task_ids: list[int], gh: GitHub) -> dict[int, dict]:
    """Собирает ссылки задач и обновляет статусы ранее сохранённых PR."""
    tasks = [t for i in task_ids if (t := db.get_task(i))]
    pending = {}
    requests = set()
    for task in tasks:
        task_id = task["id"]
        own = links.task_text(task)
        session = session_text(task["session_id"])
        explicit_cards = links.card_refs(task["card"], normalize=True)
        keys = list(explicit_cards or {
            key: url for key, url in links.card_refs(own).items() if url
        })
        if not keys:
            main = dominant_key(scan(session, gh.owner)["keys"])
            if main:
                keys.append(main)
                db.set_card(task_id, main)

        for text in (session, own):
            for key, url in links.card_refs(text).items():
                if key in keys and url:
                    db.set_card_url(f"{task['project']}:{key}", url)

        explicit = pr_refs(own)
        from_session = pr_refs(session) if keys else set()
        stored = {ref: row for row in db.task_prs(task_id) if (ref := links.pr_ref(row["url"]))}
        requests.update(explicit | from_session | stored.keys())
        pending[task_id] = (task["project"], keys, explicit, from_session, stored)

    direct = await fetch_prs(gh, requests)
    by_project = {}
    report = {}
    for task_id, (project, keys, explicit, from_session, stored) in pending.items():
        if (keys or stored) and project not in by_project:
            by_project[project] = await search_prs(gh, project)
        candidates = dict(by_project.get(project, {})) if keys else {}
        relevant = candidates.keys() | explicit | from_session | stored.keys()
        candidates.update((ref, direct[ref]) for ref in relevant if ref in direct)
        added = 0
        for ref, pr in candidates.items():
            row = stored.get(ref)
            if row is not None:
                source = row["source"]
            elif ref in explicit:
                source = "chat"
            elif keys and belongs(pr, keys):
                source = "session" if ref in from_session else "github"
            else:
                continue
            key = links.pr_card_key(pr, keys) or (row["card_key"] if row is not None else "")
            repo = row["repo"] if row is not None else f"{ref[0]}/{ref[1]}"
            db.upsert_pr(task_id, pr_row(pr, key, repo), source)
            added += 1
        if keys or explicit or stored:
            report[task_id] = {"card": " ".join(keys), "prs": added}
    return report


async def refresh_pending(db: DB, gh: GitHub) -> None:
    """Сверяет статусы открытых PR завершённых задач."""
    rows = db.conn.execute(
        "SELECT p.* FROM task_prs p JOIN tasks t ON t.id=p.task_id "
        "WHERE t.status != 'open' AND p.state='OPEN'"
    ).fetchall()
    refs = {ref for row in rows if (ref := links.pr_ref(row["url"]))}
    updated = await fetch_prs(gh, refs)
    with db.conn:
        for row in rows:
            pr = updated.get(links.pr_ref(row["url"]))
            if pr:
                db.conn.execute(
                    "UPDATE task_prs SET state=?, updated_at=unixepoch() WHERE url=? AND state='OPEN'",
                    (pr["state"], row["url"]),
                )
