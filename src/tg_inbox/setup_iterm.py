"""Install iTerm2's optional TaskBot components and manage tab preferences."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile

DOMAIN = "com.googlecode.iterm2"
APP_BUNDLES = ("iTerm.app", "iTerm2.app")
PLUGIN_NAME = "iTermBrowserPlugin.app"
PLUGIN_PAGE = "https://iterm2.com/browser-plugin.html"
PLUGIN_URL = (
    "https://github.com/gnachman/iterm2-website/raw/refs/heads/master/"
    "downloads/browser-plugin/iTermBrowserPlugin-1.0.zip"
)
PLUGIN_SHA256 = "6d41bd32fd1022cf935d3fdf92bc530f90c4d17666b981137efdfcfe42128fbd"
PLUGIN_REQUIREMENT = (
    'anchor apple generic and identifier "com.googlecode.iterm2.iTermBrowserPlugin" '
    'and certificate leaf[subject.OU] = "H7V7XYVQ7D"'
)
PREFERENCES = {
    "TabViewType": 2,
    "HideTab": False,  # Только для восстановления старых резервных копий.
    "PreserveWindowSizeWhenTabBarVisibilityChanges": True,
    "PreserveWindowSizeToKeepOnScreenWhenTabBarVisibilityChanges": False,
}
SIZE_KEYS = {key for key in PREFERENCES if key.startswith("PreserveWindowSize")}
MANUAL_TABS = (
    "Открой iTerm2 → Настройки → Внешний вид. Выбери расположение вкладок слева. "
    "В разделе «Вкладки» включи сохранение размера окна при показе и скрытии панели. "
    "Выключи ограничение сохранения размера только для окон, выходящих за экран."
)


class SetupError(RuntimeError):
    pass


def run(*args: str, timeout: int = 30, check: bool = True):
    return subprocess.run(args, capture_output=True, timeout=timeout, check=check)


def app_path(app_dirs: tuple[Path, ...]) -> Path | None:
    return next((directory / name for directory in app_dirs for name in APP_BUNDLES
                 if (directory / name / "Contents/MacOS/iTerm2").is_file()), None)


def brew_path() -> str | None:
    return shutil.which("brew") or next(
        (path for path in ("/opt/homebrew/bin/brew", "/usr/local/bin/brew")
         if os.access(path, os.X_OK)), None,
    )


def iterm_running() -> bool:
    result = run("/usr/bin/pgrep", "-x", "iTerm2", check=False)
    if result.returncode not in (0, 1):
        raise SetupError("Не удалось проверить, открыт ли iTerm2. Проверь обновление в меню приложения.")
    return result.returncode == 0


def bundle_version(path: Path, identifier: str) -> tuple[int, ...]:
    try:
        info = plistlib.loads((path / "Contents/Info.plist").read_bytes())
        version = info.get("CFBundleShortVersionString")
        if (info.get("CFBundleIdentifier") != identifier or not isinstance(version, str)
                or not re.fullmatch(r"[0-9]+(?:[.][0-9]+){1,3}", version)):
            raise ValueError
        print(f"{path.name} — {version}")
        return tuple(map(int, version.split(".")))
    except (OSError, AttributeError, ValueError, plistlib.InvalidFileException):
        raise SetupError(f"Не удалось проверить версию {path}. Проверь приложение вручную.") from None


def check_app(path: Path) -> bool:
    # Browser profiles appeared in iTerm2 3.6.
    return bundle_version(path, DOMAIN) >= (3, 6)


def check_plugin(applications: Path) -> None:
    path = applications / PLUGIN_NAME
    if not path.is_dir():
        raise SetupError("Browser Plugin отсутствует. При выборе iTerm2 установщик добавит его в /Applications.")
    if path.is_symlink() or bundle_version(path, DOMAIN + ".iTermBrowserPlugin") < (1, 0):
        raise SetupError(f"Проверь Browser Plugin в /Applications. Инструкция — {PLUGIN_PAGE}")
    try:
        run("/usr/bin/codesign", "--verify", "--deep", "--strict", "-R=" + PLUGIN_REQUIREMENT, str(path))
    except (OSError, subprocess.SubprocessError):
        raise SetupError(f"Не удалось подтвердить подпись Browser Plugin. Проверь {PLUGIN_PAGE}") from None
    print("Подпись Browser Plugin проверена.")


def ensure_app(app_dirs: tuple[Path, ...], *, allow_update: bool = False) -> Path:
    installed = app_path(app_dirs)
    if installed and check_app(installed):
        return installed
    if installed and not allow_update:
        raise SetupError("Нужен iTerm2 версии 3.6 или новее. После согласия на обновление "
                         "выполни /bin/zsh install --update-iterm или обнови через меню iTerm2.")
    if iterm_running():
        raise SetupError("iTerm2 открыт. Сохрани работу и закрой приложение самостоятельно "
                         "перед установкой или обновлением. Можно продолжить в браузере.")
    brew = brew_path()
    if not brew:
        raise SetupError("Обнови iTerm2 через меню приложения или скачай с https://iterm2.com/downloads.html.")
    result = run(brew, "list", "--cask", "--versions", "iterm2", timeout=60, check=False)
    managed = result.returncode == 0 and result.stdout.strip().startswith(b"iterm2 ")
    if installed:
        if not managed or installed.parent != app_dirs[0]:
            raise SetupError("Обнови iTerm2 через меню приложения и повтори проверку.")
        run(brew, "upgrade", "--cask", "--greedy", "iterm2", timeout=600)
    elif managed or allow_update:
        raise SetupError("Не нашёл приложение iTerm2. Проверь папку «Программы».")
    else:
        run(brew, "install", "--cask", "iterm2", timeout=600)
    installed = app_path(app_dirs)
    if not installed or not check_app(installed):
        raise SetupError("Не найден совместимый iTerm2 после установки. Проверь версию через меню приложения.")
    return installed


def ensure_plugin(applications: Path) -> None:
    target = applications / PLUGIN_NAME
    if target.is_dir():
        return
    if target.exists() or target.is_symlink():
        raise SetupError(f"Путь {target} занят. Проверь его перед установкой Browser Plugin.")
    try:
        with tempfile.TemporaryDirectory(prefix=".taskbot-plugin-", dir=applications) as work:
            staging = Path(work)
            archive = staging / "plugin.zip"
            run("/usr/bin/curl", "--fail", "--location", "--silent", "--show-error",
                "--proto", "=https", "--proto-redir", "=https", "--max-time", "90",
                "--max-filesize", str(10 * 1024 * 1024), "--output", str(archive), PLUGIN_URL,
                timeout=100)
            if hashlib.sha256(archive.read_bytes()).hexdigest() != PLUGIN_SHA256:
                raise SetupError(f"Архив Browser Plugin изменился. Установи актуальную версию с {PLUGIN_PAGE}.")
            run("/usr/bin/ditto", "-x", "-k", str(archive), str(staging))
            bundle = staging / PLUGIN_NAME
            run("/usr/bin/codesign", "--verify", "--deep", "--strict", "-R=" + PLUGIN_REQUIREMENT, str(bundle))
            run("/usr/sbin/spctl", "--assess", "--type", "execute", str(bundle))
            if target.exists() or target.is_symlink():
                raise SetupError(f"Путь {target} появился во время установки. Проверь его.")
            bundle.rename(target)
    except PermissionError:
        raise SetupError(f"Скачай Browser Plugin с {PLUGIN_PAGE} и перетащи приложение "
                         "в «Программы». Finder при необходимости попросит пароль администратора.") from None
    except (subprocess.SubprocessError, OSError):
        raise SetupError(f"Не удалось установить и проверить Browser Plugin автоматически. "
                         f"Скачай его с {PLUGIN_PAGE}, распакуй и перетащи приложение в «Программы».") from None


def read_preferences() -> dict:
    exported = run("/usr/bin/defaults", "export", DOMAIN, "-", check=False)
    if exported.returncode == 1 and b"does not exist" in exported.stderr:
        return {}
    exported.check_returncode()
    if not exported.stdout.strip():
        return {}
    return plistlib.loads(exported.stdout)


def write_preference(key: str, value: bool | int | None) -> None:
    if value is None:
        run("/usr/bin/defaults", "delete", DOMAIN, key)
    else:
        kind = "-bool" if type(value) is bool else "-int"
        encoded = str(value).lower()
        run("/usr/bin/defaults", "write", DOMAIN, key, kind, encoded)


def read_backup(path: Path) -> dict:
    if not path.exists():
        return {}
    state = json.loads(path.read_text())
    if not isinstance(state, dict) or any(
        key not in PREFERENCES or (value is not None and type(value) is not type(PREFERENCES[key]))
        for key, value in state.items()
    ):
        raise SetupError(f"Резервную копию iTerm2 в {path} не удалось прочитать.")
    return state


def write_backup(path: Path, state: dict) -> None:
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            json.dump(state, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def same(current: bool | int | None, wanted: bool | int) -> bool:
    return type(current) is type(wanted) and current == wanted


def tab_preferences(path: Path, restore: bool, *, size_only: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        before = read_backup(path)
        if restore and not before:
            print("Нет сохранённых изменений настроек вкладок.")
            return
        current = read_preferences()
        if current.get("LoadPrefsFromCustomFolder"):
            raise SetupError("iTerm2 загружает настройки из отдельной папки. " + MANUAL_TABS)
        if restore:
            for key, original in before.items():
                # A value changed later in iTerm2 belongs to the user.
                if same(current.get(key), PREFERENCES[key]):
                    write_preference(key, original)
            path.unlink(missing_ok=True)
            print("Настройки вкладок восстановлены.")
        else:
            changes = {}
            for key, wanted in PREFERENCES.items():
                value = current.get(key)
                if size_only and key not in SIZE_KEYS:
                    continue
                if key == "HideTab" or key in before or same(value, wanted):
                    continue
                if value is not None and type(value) is not type(wanted):
                    raise SetupError(f"Настройка iTerm2 {key} имеет неожиданный тип. " + MANUAL_TABS)
                changes[key] = wanted
            if changes:
                write_backup(path, {**before, **{key: current.get(key) for key in changes}})
                try:
                    for key, wanted in changes.items():
                        write_preference(key, wanted)
                except (OSError, subprocess.SubprocessError):
                    # Keep the backup as a retryable record on interruption.
                    raise SetupError("Часть настроек могла измениться. Восстанови их командой "
                                     "python -m tg_inbox.setup_iterm --restore и повтори настройку.") from None
                print("Настройки вкладок сохранены. iTerm2 может перечитать их при следующем запуске.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Настройка iTerm2 для TaskBot")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--keep-window-size", action="store_true")
    modes.add_argument("--vertical-tabs", action="store_true")
    modes.add_argument("--restore", action="store_true", help="восстановить настройки вкладок")
    modes.add_argument("--check", action="store_true")
    modes.add_argument("--update-iterm", action="store_true")
    args = parser.parse_args(argv)
    if sys.platform != "darwin":
        print("Интеграция с iTerm2 доступна на macOS.", file=sys.stderr)
        return 1
    applications = Path("/Applications")
    dirs = (applications, Path.home() / "Applications")
    try:
        if args.check:
            app = app_path(dirs)
            compatible = app is not None and check_app(app)
            if not app:
                print("iTerm2 не найден.")
            elif not compatible:
                print("Для панели требуется обновление iTerm2 до 3.6 или новее.")
            else:
                print("Версия iTerm2 поддерживает браузерные профили.")
            print("iTerm2 открыт." if iterm_running() else "iTerm2 закрыт.")
            prefs = read_preferences()
            if app:
                print("Сохранение размера окна iTerm2:", "включено" if all(
                    same(prefs.get(k), PREFERENCES[k]) for k in SIZE_KEYS) else "можно включить с --iterm --keep-window-size")
                if prefs.get("LoadPrefsFromCustomFolder"):
                    print("Расположение вкладок iTerm2 — настройки из отдельной папки.")
                elif same(prefs.get("TabViewType"), PREFERENCES["TabViewType"]):
                    print("Расположение вкладок iTerm2 — слева.")
                else:
                    print("Вкладки iTerm2 можно переместить влево с --iterm --vertical-tabs.")
            check_plugin(applications)
            return 0 if compatible else 1
        if args.update_iterm:
            ensure_app(dirs, allow_update=True)
            return 0
        from .instance import SUPPORT as support
        path = support / "iterm-appearance.json"
        if not args.restore:
            ensure_app(dirs)
            ensure_plugin(applications)
            check_plugin(applications)
        from .config import load
        from .db import DB
        from .iterm_environment import change
        db = DB(load(False).data_dir / "tg-inbox.db")
        try:
            state = change(db, not args.restore, path, installer=True,
                           keep_size=args.keep_window_size, vertical_tabs=args.vertical_tabs)
            print(state["message"])
            if not args.restore:
                print(state.get("profile") or "TaskBot", "— Тема → Вкладки iTerm2 → Вернуть свои настройки. Или ./install --restore-iterm")
        finally:
            db.conn.close()
    except SetupError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (subprocess.SubprocessError, ValueError, OSError):
        print("Не удалось завершить настройку iTerm2. Проверь приложение через меню iTerm2, "
              "затем повтори /bin/zsh install --check. Работу можно продолжить в браузере.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
