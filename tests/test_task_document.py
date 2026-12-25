from html.parser import HTMLParser
from types import SimpleNamespace

import pytest

from tg_inbox.db import DB
from tg_inbox.task_document import document
from tg_inbox.web import Panel


class Page(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.tags = []
        self.attributes = []
        self.text = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        self.attributes.append(dict(attrs))

    def handle_data(self, data):
        self.text.append(data)

    @property
    def hrefs(self):
        return [attrs["href"] for attrs in self.attributes if "href" in attrs]


def test_task_document_renders_full_task_from_panel_adapters():
    panel = Panel.__new__(Panel)
    panel.db = DB(":memory:")
    panel.cfg = SimpleNamespace(card_url="")
    details = (
        "Начало описания\n\n"
        "Проверить (https://example.org/demo?a=1&b=2).\n"
        "См. [(HTTP://example.org/doc(v2))].\n"
        + "Продолжение. " * 350
        + "\nКонец описания"
    )
    task_id = panel.db.create_task("Исправить <вёрстку>", details, "К пятнице", "studio-web")
    panel.db.set_session(task_id, "private-session-id")
    panel.db.set_worktree(task_id, "/Users/test/private-worktree")
    panel.db.set_agent(task_id, '{"token":"private-agent-token"}')
    card_url = "https://issues.example.test/card/SITE-10"
    panel.db.set_card(task_id, card_url)
    pr_url = "https://github.com/example/site/pull/31"
    panel.db.upsert_pr(task_id, {
        "repo": "site",
        "number": 31,
        "url": pr_url,
        "title": "Fix layout",
        "state": "MERGED",
    }, "github")
    panel.db.put_artifact(task_id, "/Users/test/private-worktree/result.html", "Итог & примеры")
    task = panel.db.get_task(task_id)
    artifacts = [panel.artifact_info(row) for row in panel.db.task_artifacts(task_id)]

    response = document(task, panel.links_for(task, []), artifacts)
    page = Page(response.text)
    text = "".join(page.text)

    assert response.content_type == "text/html"
    assert response.charset == "utf-8"
    assert page.hrefs == [
        "https://example.org/demo?a=1&b=2", "HTTP://example.org/doc(v2)", card_url, pr_url, artifacts[0]["url"],
    ]
    for content in ("Исправить <вёрстку>", "studio-web", "Открыта", "К пятнице", details, "SITE-10",
                    "PR site#31", "Слит", "Итог & примеры"):
        assert content in text
    for private in ("private-session-id", "private-agent-token", "/Users/test/private-worktree"):
        assert private not in response.text


@pytest.mark.parametrize(("status", "label"), [("done", "Выполнена"), ("dropped", "Отменена")])
def test_task_document_handles_empty_task_fields(status, label):
    db = DB(":memory:")
    task_id = db.create_task("Без деталей", "", "")
    db.conn.execute("UPDATE tasks SET status = ? WHERE id = ?", (status, task_id))

    response = document(db.get_task(task_id), [], [])

    assert label in response.text
    assert "Без срока" in response.text
    assert "Описание не добавлено" in response.text


def test_task_document_limits_active_content_and_links():
    db = DB(":memory:")
    injection = '<script>alert("привет")</script><img src="https://example.org/pixel">'
    task_id = db.create_task(injection, injection, injection, injection)
    task = db.get_task(task_id)
    good_url = 'https://example.org/?q="x"&n=2'
    real_artifact_url = f"/api/tasks/{task_id}/artifacts/1"
    links = [{"url": good_url, "label": injection}]
    links.extend(
        {"url": url, "label": "Небезопасная ссылка"}
        for url in ("javascript:alert(1)", "data:text/html,<p>bad", "file:///tmp/test.html",
                    "//example.org/path", "https:///missing-host", " https://example.org/",
                    "https://example.org\\path", "https://user:password@example.org/")
    )
    artifacts = [
        {"id": 1, "url": real_artifact_url, "label": injection},
        {"id": 2, "url": "//example.org/demo", "label": "Внешнее вложение"},
        {"id": 3, "url": f"/api/tasks/{task_id + 1}/artifacts/3", "label": "Вложение другой задачи"},
        {"id": 4, "url": f"/api/tasks/{task_id}/artifacts/5", "label": "Другой документ"},
    ]

    response = document(task, links, artifacts)
    page = Page(response.text)

    csp = response.headers["Content-Security-Policy"]
    assert "sandbox;" in csp and "allow-scripts" not in csp
    assert "default-src 'none'" in csp and "script-src 'none'" in csp
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert not {"script", "img", "iframe", "link"}.intersection(page.tags)
    assert not any("src" in attrs or "onload" in attrs for attrs in page.attributes)
    # URL внутри пользовательского текста может стать ссылкой, а не загрузкой ресурса.
    assert page.hrefs == ["https://example.org/pixel", good_url, real_artifact_url]
    assert "&lt;script&gt;" in response.text
    assert 'name="theme" id="theme-auto" checked' in response.text
    assert 'name="theme" id="theme-light"' in response.text
    assert 'name="theme" id="theme-dark"' in response.text
