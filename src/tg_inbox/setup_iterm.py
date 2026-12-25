"""Install iTerm2's optional TaskBot components and manage tab preferences."""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import plistlib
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


def ensure_app(app_dirs: tuple[Path, ...]) -> Path:
    installed = app_path(app_dirs)
    brew = brew_path()
    if brew:
        managed = run(brew, "list", "--cask", "--versions", "iterm2", timeout=60, check=False)
        is_managed = managed.returncode == 0 and managed.stdout.strip().startswith(b"iterm2 ")
        if installed and is_managed:
            if iterm_running():
                print("iTerm2 открыт. Обновление доступно после закрытия сессий и повторного запуска настройки.")
            else:
                print("Проверяю обновления iTerm2 через Homebrew.", flush=True)
                run(brew, "upgrade", "--cask", "--greedy", "iterm2", timeout=600)
        elif not installed:
            if is_managed:
                raise SetupError("Homebrew видит пакет iTerm2, но приложение отсутствует. "
                                 "Восстанови его командой brew reinstall --cask iterm2.")
            if iterm_running():
                raise SetupError("iTerm2 уже открыт из другой папки. Перемести его в /Applications "
                                 "или закрой после завершения сессий и повтори установку.")
            print("Устанавливаю iTerm2 через Homebrew.", flush=True)
            run(brew, "install", "--cask", "iterm2", timeout=600)
        else:
            print("Для этой установки проверь версию через меню iTerm2 → Проверить обновления.")
    elif installed:
        print("Для этой установки проверь версию через меню iTerm2 → Проверить обновления.")
    else:
        raise SetupError("Скачай iTerm2 с https://iterm2.com/downloads.html, перетащи его в "
                         "«Программы» и повтори настройку.")
    installed = app_path(app_dirs)
    if not installed:
        raise SetupError("Не найден iTerm2 в «Программах». Проверь, завершилась ли установка.")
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


def tab_preferences(path: Path, restore: bool) -> None:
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
    parser.add_argument("--restore", action="store_true", help="восстановить настройки вкладок")
    args = parser.parse_args(argv)
    if sys.platform != "darwin":
        print("Интеграция с iTerm2 доступна на macOS.", file=sys.stderr)
        return 1
    support = Path.home() / "Library/Application Support/TaskBot"
    applications = Path("/Applications")
    path = support / "iterm-appearance.json"
    try:
        if not args.restore:
            ensure_app((applications, Path.home() / "Applications"))
            ensure_plugin(applications)
        from .config import load
        from .db import DB
        from .iterm_environment import change
        db = DB(load(False).data_dir / "tg-inbox.db")
        try:
            print(change(db, not args.restore, path, installer=True)["message"])
        finally:
            db.conn.close()
    except SetupError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (subprocess.SubprocessError, ValueError, OSError):
        print("Не удалось завершить настройку iTerm2. Проверь, открывается ли приложение, "
              "и разрешено ли изменение настроек. " + MANUAL_TABS, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
