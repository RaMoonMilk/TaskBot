"""Доступ к зарегистрированным HTML внутри рабочей копии проекта."""

import os
import stat
from contextlib import ExitStack, contextmanager
from pathlib import Path

DOCUMENT_HEADERS = {
    "Content-Security-Policy": (
        "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; "
        "style-src 'unsafe-inline'; img-src data: blob:; font-src data:; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


@contextmanager
def open_html(path: Path, roots: list[Path]):
    """Открываем каждый компонент без перехода по симлинкам, в том числе при повторном GET."""
    if path.suffix.lower() != ".html" or ".." in path.parts:
        raise ValueError("Нужен файл .html внутри проекта")
    root = next((r for r in roots if path.is_relative_to(r)), None)
    if root is None or path == root:
        raise ValueError("Файл вне рабочей копии проекта")
    components = path.relative_to(root).parts
    dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as stack:
        parent = os.open(root, dir_flags)
        stack.callback(os.close, parent)
        for part in components[:-1]:
            parent = os.open(part, dir_flags, dir_fd=parent)
            stack.callback(os.close, parent)
        fd = os.open(components[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        stack.callback(os.close, fd)
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("Нужен обычный файл .html")
        with os.fdopen(fd, "rb", closefd=False) as file:
            yield file
