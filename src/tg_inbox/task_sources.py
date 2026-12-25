"""Project-specific, user-confirmed links. Never fetch tracker URLs."""
import json
import re
from urllib.parse import urlsplit

from . import links


def history(panel, key):
    return json.loads(panel.db.get_setting("task-links." + key) or '{"version":0,"current":null}')


def proposal(panel, key, directory):
    saved = history(panel, key)
    result = dict(current=saved["current"], version=saved["version"], draft=None,
                  rollback="previous" in saved, warning="")
    path = directory / "task-links.json"
    try:
        if directory.resolve() != panel.cfg.data_dir.resolve() / "setup-sessions" / "automation" / key:
            raise ValueError
        if not path.exists():
            return result
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 4096:
            raise ValueError
        data = json.loads(path.read_text())
        if not isinstance(data, dict) or set(data) != {"base", "label", "template"} or type(data["base"]) != int:
            raise ValueError
        if data["base"] != saved["version"]:
            return result
        label, template = data["label"], data["template"]
        if not isinstance(label, str) or not re.fullmatch(r"[\w .-]{1,48}", label) or not label.strip():
            raise ValueError
        if not isinstance(template, str) or len(template) > 512:
            raise ValueError
        if template:
            if not re.fullmatch(r"https://[A-Za-z0-9.-]+/[\w./~-]*(?:\{key\}|\{number\}|/)", template):
                raise ValueError
            url = urlsplit(template)
            if "." not in url.netloc or any(p in (".", "..") for p in url.path.split("/")):
                raise ValueError
        result["draft"] = dict(label=label.strip(), template=template)
    except (ValueError, OSError, RecursionError):
        result["warning"] = "Проверь task-links.json. Нужен HTTPS-шаблон без параметров или пустая строка."
    return result


def change(panel, key, action, state):
    if not state:
        raise ValueError("Настройка недоступна.")
    saved = history(panel, key)
    updated = dict(version=saved["version"] + 1)
    if action == "apply-links" and state["draft"]:
        updated.update(current=state["draft"], previous=saved["current"])
    elif action == "rollback-links" and "previous" in saved:
        updated.update(current=saved["previous"])
    else:
        raise ValueError("Нет предложения или предыдущей настройки.")
    panel.db.set_setting("task-links." + key, json.dumps(updated, ensure_ascii=False))


def attach(item, source):
    related = item["links"]
    template = source and source["template"]
    if template:
        text = links.task_text(item)
        prefix = template.split("{")[0]
        key_mode = template.endswith("{key}")
        numeric = template.endswith("{number}")
        pattern = r"[A-Z][A-Z0-9]{1,15}-\d+" if key_mode else r"\d+" if numeric else r"[\w-]+"
        keys = re.findall(r"(?<![\w/=?])" + re.escape(prefix) + "(" + pattern + r")(?=$|[\s?#,.)>])", text)
        plain = re.sub(r"https?://\S+", " ", text)
        if key_mode:
            keys.extend(links.card_keys(plain))
        elif numeric:
            keys.extend(re.findall(r"(?i)\b(?:issue|задача)\s*#(\d+)\b", plain))
        seen = {link["card_key"] for link in related if link.get("kind") == "card"}
        for key in dict.fromkeys(keys):
            if key not in seen and not any(link["url"] == prefix + key for link in related):
                related.append(dict(kind="card", card_key=key, label=source["label"] + " · " + key,
                                    url=prefix + key, state=""))
    if not any(link.get("kind") == "card" for link in related):
        item["task_document"] = dict(label="Задача #" + str(item["id"]), url=f"/api/tasks/{item['id']}/document")
