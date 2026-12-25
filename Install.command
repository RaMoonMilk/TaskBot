#!/bin/zsh
set -eu
umask 077
cd "${0:A:h}"
print 'Создам новую копию TaskBot без прежних задач и подключения к Telegram.'
print '1 — iTerm2 с отдельным профилем Codex. Откат в меню «Тема → Вкладки iTerm2».'
print '2 — Открыть панель в браузере, оставить iTerm2 как есть.'
read -r 'choice?Выбери 1 или 2. Для отмены нажми Enter. '
case "$choice" in
  1)
    print 'Настройки вкладок и размера действуют на все окна iTerm2. Откат доступен в меню «Тема».'
    read -r 'keep?1 — сохранять размер, 2 — вкладки слева и сохранение размера, Enter — оставить как есть. '
    if [[ $keep == 2 ]]; then
      exec /bin/zsh install --new-copy --iterm --vertical-tabs
    elif [[ $keep == 1 ]]; then
      exec /bin/zsh install --new-copy --iterm --keep-window-size
    fi
    exec /bin/zsh install --new-copy --iterm ;;
  2) exec /bin/zsh install --new-copy ;;
  *) print 'Установка отменена.' ;;
esac
