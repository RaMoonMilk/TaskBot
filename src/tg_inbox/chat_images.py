"""Local chat attachments. Only server-generated names reach the filesystem."""
import base64
import hashlib
import io
import secrets
from contextlib import contextmanager

from aiohttp import web
from PIL import Image

FORMATS = {"png": "PNG", "jpeg": "JPEG", "webp": "WEBP"}
MIB = 1024 * 1024


def decode(values):
    if not isinstance(values, list) or len(values) > 6:
        raise ValueError("Можно приложить до 6 изображений.")
    result = []
    total = 0
    for value in values:
        if not isinstance(value, str):
            raise ValueError("Неверное изображение.")
        header, _, payload = value.partition(",")
        kind = header.removeprefix("data:image/").removesuffix(";base64")
        if kind not in FORMATS or header != f"data:image/{kind};base64":
            raise ValueError("Поддерживаются PNG, JPEG и WebP.")
        try:
            data = base64.b64decode(payload, validate=True)
            total += len(data)
            if len(data) > 10 * MIB or total > 20 * MIB:
                raise ValueError("До 10 МБ на фото и 20 МБ на сообщение.")
            with Image.open(io.BytesIO(data), formats=[FORMATS[kind]]) as image:
                if image.width * image.height > 32_000_000 or getattr(image, "is_animated", False):
                    raise ValueError("Нужен статичный снимок до 32 мегапикселей.")
                image.load()
        except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
            raise ValueError("Не удалось прочитать изображение.") from exc
        result.append((kind, data, hashlib.sha256(data).hexdigest()))
    return result


@contextmanager
def staged(cfg, images):
    paths = []
    try:
        if images:
            folder = cfg.data_dir / "chat-images"
            folder.mkdir(mode=0o700, exist_ok=True)
            for kind, data, _ in images:
                path = folder / (secrets.token_hex(20) + "." + kind)
                with path.open("xb") as f:
                    paths.append(path)
                    path.chmod(0o600)
                    f.write(data)
        yield paths
    finally:
        for path in paths:
            path.unlink(missing_ok=True)


def register(db, turn_id, paths, images, items):
    for path, (_, _, digest) in zip(paths, images, strict=True):
        image_id = db.conn.execute(
            "INSERT INTO chat_images(turn_id,name,digest) VALUES(?,?,?)", (turn_id, path.name, digest)
        ).lastrowid
        db.conn.executemany("INSERT OR IGNORE INTO task_images(task_id,image_id) VALUES(?,?)",
                            [(item["id"], image_id) for item in items if item["action"] != "close"])


def turn_images(db, turn_id):
    return db.conn.execute("SELECT name,digest FROM chat_images WHERE turn_id=? ORDER BY id", (turn_id,)).fetchall()


def task_images(db, task):
    return db.conn.execute(
        "SELECT i.name FROM task_images a JOIN chat_images i ON i.id=a.image_id "
        "JOIN chat_turns t ON t.id=i.turn_id WHERE a.task_id=? AND t.project=? ORDER BY i.id",
        (task["id"], task["project"]),
    ).fetchall()


def links(rows):
    return [{"url": "/api/chat/images/" + row["name"]} for row in rows]


def file_response(panel, request):
    name = request.match_info["name"]
    if not panel.db.conn.execute("SELECT 1 FROM chat_images WHERE name=?", (name,)).fetchone():
        raise web.HTTPNotFound()
    path = panel.cfg.data_dir / "chat-images" / name
    if path.is_symlink() or not path.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(path, headers={"X-Content-Type-Options": "nosniff",
                                           "Cross-Origin-Resource-Policy": "same-origin",
                                           "Cache-Control": "private, no-store"})
