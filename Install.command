#!/bin/zsh
set -eu
umask 077
cd "${0:A:h}"
target="$HOME/Applications/TaskBot"
if [[ "$PWD" != "$target" ]]; then
  if [[ -e "$target" || -L "$target" || -f "$HOME/Library/LaunchAgents/local.taskbot.web.plist" ]]; then
    print -u2 'Уже есть установка TaskBot. Открой Start.html и попроси Codex проверить её. Файлы сохранены.'
    exit 1
  fi
  mkdir -p "$HOME/Applications"
  mkdir "$target"
  cp -R install bin src skills app README.md INSTALL.md Start.html Install.command .env.example pyproject.toml uv.lock .python-version hub-template.md "$target/"
  cd "$target"
fi
print 'Устанавливаю TaskBot для браузера. Настройки iTerm2 останутся прежними.'
exec /bin/zsh install
