"""Оформление новых терминальных вкладок TaskBot в iTerm2."""
import asyncio
import hashlib
import json
import stat
import subprocess
import tempfile
import uuid
from pathlib import Path

from aiohttp import web

from .instance import SUFFIX, INSTANCE

PROFILE = Path.home() / "Library/Application Support/iTerm2/DynamicProfiles/taskbot-graphite.json"
NAME = "TaskBot Graphite"
GUID = "FC8A1820-33BE-4BCA-9405-A88A9A67132C"
SETTING = "iterm.graphite.size"
THEME_SETTING = "iterm.theme"
PROFILE_FILES_SETTING = "iterm.theme_files"
SIZES = (12, 13, 14, 15)
DEFAULT = {"theme": "default", "size": None}
THEME_NAMES = {
    "graphite": "Graphite", "onedark": "One Dark", "navy": "Navy", "nord": "Nord", "light": "Light",
}
THEME_COLORS = {
    # Фон, текст, жирный, курсор, текст курсора и выделение из палитр TaskBot.
    "onedark": ("282c34", "abb2bf", "e6e9ef", "61afef", "1b1f27", "344455"),
    "navy": ("0e1726", "bac6da", "eef3fb", "5aa2ff", "06101e", "1c3253"),
    "nord": ("2e3440", "d8dee9", "eceff4", "88c0d0", "242933", "44516a"),
    "light": ("f4f4f5", "383a42", "16171b", "3a70e0", "ffffff", "e8eefc"),
}
ANSI_COLORS = {
    "onedark": (
        "21252b", "e06c75", "98c379", "e5c07b", "61afef", "c678dd", "56b6c2", "abb2bf",
        "9aa1ad", "ee8d95", "b4da98", "f5d69e", "a9d1f5", "d9a0ed", "8ed9e1", "e6e9ef",
    ),
    "navy": (
        "0a111d", "ff7b86", "7ad08c", "f0c674", "5aa2ff", "b69cf6", "63d3e0", "bac6da",
        "8e9bb3", "ff8f99", "a3e7b0", "ffe0a3", "a8cbff", "d4c4ff", "9eebf1", "eef3fb",
    ),
    "nord": (
        "292e39", "bf616a", "a3be8c", "ebcb8b", "81a1c1", "b48ead", "8fbcbb", "d8dee9",
        "7b88a1", "eba9af", "b9d3a3", "f5dea9", "88c0d0", "d4b3cc", "bfe0ea", "eceff4",
    ),
    "light": (
        "16171b", "e45649", "50a14f", "c18401", "3a70e0", "a626a4", "0b77a8", "383a42",
        "5e6270", "c02d20", "2f7a2e", "8a5d00", "2a4fa8", "842183", "075e86", "6b7080",
    ),
}


def color(rgb):
    return {"Color Space": "sRGB", **{
        channel + " Component": int(rgb[i:i+2], 16) / 255
        for i, channel in zip((0, 2, 4), ("Red", "Green", "Blue"))
    }}


def document(size):
    palette = ("151618", "f87171", "4ade80", "facc15", "6b9bff", "c084fc", "22d3ee", "e8e8e6",
               "9a9a94", "fca5a5", "86efac", "fde047", "a9c2ff", "d8b4fe", "67e8f9", "ffffff")
    colors = {"Background": "151618", "Foreground": "e8e8e6", "Bold": "ffffff",
              "Cursor": "6b9bff", "Cursor Text": "101113", "Selection": "25324d",
              "Selected Text": "ffffff", **{f"Ansi {i}": value for i, value in enumerate(palette)}}
    return {"Profiles": [{
        "Name": NAME, "Guid": GUID, "Custom Command": "No", "Normal Font": f"Menlo-Regular {size}",
        "Use Non-ASCII Font": False, "Use Separate Colors for Light and Dark Mode": False,
        "Transparency": 0, **{key + " Color": color(value) for key, value in colors.items()},
    }]}


def themed_document(theme, size):
    profile = document(size)["Profiles"][0]
    profile["Name"] = (f"TaskBot Codex {INSTANCE[:8]}" if INSTANCE else "TaskBot") + f" {THEME_NAMES[theme]} {size}"
    profile["Guid"] = str(uuid.uuid5(uuid.UUID(GUID), f"{theme}:{size}{SUFFIX}")).upper()
    if theme != "graphite":
        keys = ("Background", "Foreground", "Bold", "Cursor", "Cursor Text", "Selection")
        for key, rgb in zip(keys, THEME_COLORS[theme]):
            profile[f"{key} Color"] = color(rgb)
        profile["Selected Text Color"] = profile["Bold Color"]
        for index, rgb in enumerate(ANSI_COLORS[theme]):
            profile[f"Ansi {index} Color"] = color(rgb)
    return {"Profiles": [profile]}


def theme_path(theme, size):
    return PROFILE.with_name(f"taskbot-{theme}-{size}{SUFFIX}.json")


def matches_profile(path, expected):
    if path.is_symlink() or not path.is_file():
        return False
    try:
        return json.loads(path.read_text()) == expected
    except (OSError, ValueError):
        return False


def validate(theme, size):
    if theme == "default" and size is None:
        return
    if not isinstance(theme, str) or theme not in (*THEME_NAMES, "auto", "default"):
        raise ValueError("Выбери тему iTerm2.")
    if theme == "default":
        raise ValueError("В стандартном профиле кегль задаёт iTerm2.")
    if type(size) is not int or size not in SIZES:
        raise ValueError("Выбери размер от 12 до 15.")


def active_theme(db):
    saved = db.get_setting(THEME_SETTING)
    if saved is not None:
        try:
            value = json.loads(saved)
            if not isinstance(value, dict) or set(value) != {"theme", "size"}:
                return DEFAULT.copy()
            validate(value["theme"], value["size"])
            return value
        except ValueError:
            return DEFAULT.copy()

    legacy_size = db.get_setting(SETTING)
    if legacy_size in {str(size) for size in SIZES}:
        size = int(legacy_size)
        if matches_profile(PROFILE, document(size)):
            return {"theme": "graphite", "size": size}
    return DEFAULT.copy()


def owned_profiles(db):
    try:
        paths = json.loads(db.get_setting(PROFILE_FILES_SETTING) or "{}")
    except ValueError:
        return {}
    return paths if isinstance(paths, dict) else {}


def cleanup_profiles(db, keep_guid=None):
    """Remove theme files created by this installation and still unchanged."""
    profiles = owned_profiles(db)
    allowed_paths = {
        str(theme_path(theme, size)): uuid.uuid5(uuid.UUID(GUID), f"{theme}:{size}{SUFFIX}").hex
        for theme in THEME_NAMES for size in SIZES
    }
    try:
        protected_guid = uuid.UUID(keep_guid).hex if keep_guid else None
    except (AttributeError, ValueError):
        protected_guid = None
    kept = {}
    removed = 0
    for name, expected in profiles.items():
        if name not in allowed_paths or not isinstance(expected, dict):
            continue
        if allowed_paths[name] == protected_guid:
            kept[name] = expected
            continue
        path = Path(name)
        try:
            before = path.lstat()
            if not stat.S_ISREG(before.st_mode):
                continue
            if (before.st_dev, before.st_ino) != (expected.get("device"), expected.get("inode")):
                continue
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            after = path.lstat()
            if digest != expected.get("sha256") or before != after:
                continue
            path.unlink()
        except FileNotFoundError:
            continue
        removed += 1
    if profiles:
        db.set_setting(PROFILE_FILES_SETTING, json.dumps(kept))
    return removed


def configure_theme(db, theme, size):
    validate(theme, size)
    themes = ("onedark", "light") if theme == "auto" else (theme,)
    pending = {}
    for name in themes:
        if name == "default":
            continue
        path = theme_path(name, size)
        expected = themed_document(name, size)
        if path.is_symlink() or path.exists():
            if not matches_profile(path, expected):
                raise ValueError(f"Файл профиля iTerm2 {path.name} уже занят.")
        else:
            pending[path] = expected

    profiles = owned_profiles(db) if pending else {}
    for path, expected in pending.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path.parent.parent) as tmp:
            source = Path(tmp) / path.name
            encoded = json.dumps(expected, indent=2).encode()
            source.write_bytes(encoded)
            try:
                path.hardlink_to(source)
            except FileExistsError:
                if not matches_profile(path, expected):
                    raise ValueError(f"Файл профиля iTerm2 {path.name} уже занят.") from None
            else:
                info = source.stat()
                profiles[str(path)] = {
                    "device": info.st_dev,
                    "inode": info.st_ino,
                    "sha256": hashlib.sha256(encoded).hexdigest(),
                }
                db.set_setting(PROFILE_FILES_SETTING, json.dumps(profiles))
    db.set_setting(THEME_SETTING, json.dumps({"theme": theme, "size": size}))


def system_theme():
    try:
        result = subprocess.run(
            ["/usr/bin/defaults", "read", "-g", "AppleInterfaceStyle"],
            capture_output=True, text=True, timeout=1, check=False,
        )
        if result.returncode == 0 and result.stdout.strip().casefold() == "dark":
            return "onedark"
    except (OSError, subprocess.TimeoutExpired):
        pass
    return "light"


def profile_name(theme, size):
    expected = themed_document(theme, size)
    if matches_profile(theme_path(theme, size), expected):
        return expected["Profiles"][0]["Name"]
    if not INSTANCE and theme == "graphite" and matches_profile(PROFILE, document(size)):
        return NAME
    return ""


async def launch_profile(db):
    selected = active_theme(db)
    theme, size = selected["theme"], selected["size"]
    if theme == "default":
        return ""
    if theme == "auto":
        theme = await asyncio.to_thread(system_theme)
    return profile_name(theme, size)


def active_size(db):
    selected = active_theme(db)
    if selected["theme"] == "graphite" and profile_name("graphite", selected["size"]):
        return selected["size"]
    return None


def configure(db, size):
    configure_theme(db, "default" if size is None else "graphite", size)


def install(app, db):
    async def theme(request):
        if request.method == "POST":
            try:
                data = await request.json()
                if not isinstance(data, dict) or set(data) != {"theme", "size"}:
                    raise ValueError("Укажи тему и размер шрифта.")
                configure_theme(db, data["theme"], data["size"])
            except (OSError, json.JSONDecodeError):
                return web.json_response({"error": "Проверь данные и доступ к файлам профилей iTerm2."}, status=400)
            except ValueError as exc:
                return web.json_response({"error": str(exc)}, status=400)
        return web.json_response(active_theme(db), headers={"Cache-Control": "no-store"})

    async def graphite(request):
        if request.method == "POST":
            try:
                data = await request.json()
                if not isinstance(data, dict) or set(data) != {"size"}:
                    raise ValueError("Укажи размер шрифта.")
                configure(db, data["size"])
            except (OSError, json.JSONDecodeError):
                return web.json_response({"error": "Проверь доступ к файлу профиля iTerm2."}, status=400)
            except ValueError as exc:
                return web.json_response({"error": str(exc)}, status=400)
        return web.json_response({"size": active_size(db)}, headers={"Cache-Control": "no-store"})

    app.router.add_get("/api/iterm/theme", theme)
    app.router.add_post("/api/iterm/theme", theme)
    app.router.add_get("/api/iterm/graphite", graphite)
    app.router.add_post("/api/iterm/graphite", graphite)
