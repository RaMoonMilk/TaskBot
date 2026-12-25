(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const start = byId('tik-start');
  const tour = document.createElement('div');
  tour.id = 'tik-tour';
  tour.hidden = true;
  tour.innerHTML = `
    <div id="tik-light"></div>
    <div id="tik-place">
      <img id="tik-bird" alt="" src="/onboarding/tik.png">
      <section id="tik-card" role="dialog" aria-labelledby="tik-title" aria-describedby="tik-copy">
        <div id="tik-inner">
          <div id="tik-head"><span id="tik-dots" aria-hidden="true"></span><span id="tik-count"></span></div>
          <div aria-live="polite"><h2 id="tik-title" tabindex="-1"></h2><p id="tik-copy"></p></div>
          <div id="tik-extra"></div>
          <p id="tik-error" role="alert" hidden></p>
          <div id="tik-foot">
            <button type="button" class="ghost" id="tik-back" aria-label="Назад">←</button>
            <button type="button" class="link" id="tik-skip">Пропустить</button>
            <button type="button" id="tik-next"></button>
          </div>
        </div>
      </section>
    </div>`;
  document.body.append(tour);
  const sample = document.createElement('div');
  sample.id = 'tik-lesson';
  sample.hidden = true;
  sample.innerHTML = '<div><small>Учебный пример</small><b>Проверить загрузку файлов</b></div><button type="button" class="primary">Агент ↗</button>';
  byId('chat-panel').after(sample);
  const place = byId('tik-place'), light = byId('tik-light'), extra = byId('tik-extra');
  const notice = document.querySelector('.notice-settings');
  const nameOfTerminal = () => byId('agent-terminal').selectedOptions[0]?.textContent || 'терминале';
  let profile, index = 0, busy = false, anchor, autoChecked = false, openBefore, initialY;
  let demo = '', skillTicket = 0;
  const steps = [
    ['chat-form', 'Привет, я Тик!', 'Покажу, как поставить задачу и запустить Codex. Как к тебе обращаться в чате?', 'Дальше →'],
    ['project-box', 'Выбери проект', 'Выбери проект вверху или укажи папку, в которой будет работать Codex.'],
    ['agent-terminal-box', 'Где открыть Codex?', 'Выбери терминал вверху. Когда откроешь TaskBot в iTerm2 или Orca, я подставлю эту среду автоматически.'],
    ['project-box', 'Как начнём работу?', 'Выбери старт для новых сессий и настрой Auto. Он добавляет инструкции TaskBot к правилам проекта.'],
    ['notifications-panel', 'Куда присылать пинги?', 'Выбери каналы в подсвеченном блоке. Уведомление останется здесь, пока ты не нажмёшь «Прочитано».'],
    ['chat-form', 'Попробуй поставить задачу', 'Напиши задачу в поле ниже. Это тренировка. В рабочем чате можно также диктовать и вставлять снимки через ⌘V.', 'Показать →'],
    ['tik-lesson', 'Один клик до старта', '', 'Дальше →'],
    ['pings', 'Я слежу за событиями', 'Например, напиши в чат «Сообщи, когда смержат все PR задачи №12». Здесь появится ожидание, а при мерже придёт один пинг.'],
    ['chat-form', 'Можно начинать!', 'Напиши первую задачу в TaskBot AI. Если захочешь повторить знакомство или поменять настройки, нажми на меня в верхней панели.', 'В чат →'],
  ];
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(v, hi));
  function localTour(value) {
    try {
      if (value === undefined) return sessionStorage.getItem('taskbot.tour.active') === '1';
      if (value) sessionStorage.setItem('taskbot.tour.active','1');
      else sessionStorage.removeItem('taskbot.tour.active');
    } catch { return false; }
  }
  function layout() {
    if (tour.hidden || !anchor) return;
    const rect = anchor.getBoundingClientRect();
    const pad = 5, gap = 18, w = innerWidth, h = innerHeight;
    const left = clamp(rect.left - pad, 3, w - 3), top = clamp(rect.top - pad, 3, h - 3);
    const right = clamp(rect.right + pad, left, w - 3), bottom = clamp(rect.bottom + pad, top, h - 3);
    Object.assign(light.style, { left:left+'px', top:top+'px', width:right-left+'px', height:bottom-top+'px' });
    const pw = place.offsetWidth, ph = place.offsetHeight;
    const flip = left + rect.width / 2 > w * .6;
    place.classList.toggle('flip', flip);
    let x = flip ? right - pw : left + Math.max(0, (rect.width - pw) * .17);
    let y = bottom + gap;
    if (y + ph > h - 12) {
      if (left > pw + 28 || w - right > pw + 28) {
        const atLeft = left > pw + 28;
        x = atLeft ? left - pw - gap : right + gap;
        place.classList.toggle('flip', atLeft);
        y = top + (rect.height - ph) / 2;
      } else if (top > ph + gap + 10 || top > h - bottom) y = top - ph - gap;
    }
    place.style.transform = 'translate('+clamp(x,10,w-pw-10)+'px,'+clamp(y,10,h-ph-10)+'px)';
  }
  async function api(payload) {
    const res = await fetch('/api/onboarding', payload === undefined ? {} : {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw Error(data.error || 'Не удалось сохранить настройки.');
    return data;
  }

  const setupNames = {
    telegram: 'Telegram',
    iterm: 'iTerm2',
    github: 'GitHub и PR',
    project: 'Проект',
    automation: 'Автоматизация',
    diagnostics: 'Диагностика',
    uninstall: 'Отключение и откат',
  };
  let telegramConnected = false, setupRequest, setupBusy = false;

  function syncSetup() {
    for (const box of document.querySelectorAll('.codex-setup')) {
      const module = box.querySelector('select')?.value ?? 'telegram';
      const button = box.querySelector('button');
      button.disabled = setupBusy;
      button.textContent = module === 'telegram'
        ? telegramConnected ? 'Проверить Telegram' : 'Подключить Telegram'
        : 'Открыть Codex';
    }
  }

  function refreshSetup() {
    setupRequest ??= window.taskbotSetupRequest()
      .then(state => { telegramConnected = state.telegram === true; })
      .catch(() => {})
      .finally(() => { setupRequest = null; syncSetup(); });
    return setupRequest;
  }

  function setupControls(container, chooseModule = false) {
    const box = document.createElement('div');
    box.className = 'codex-setup';
    const select = document.createElement('select');
    if (chooseModule) {
      select.setAttribute('aria-label', 'Раздел настройки');
      for (const [value, title] of Object.entries(setupNames)) select.add(new Option(title, value));
      select.onchange = syncSetup;
      box.append(select);
    }

    const button = document.createElement('button');
    button.type = 'button';
    if (container.id === 'tik-telegram') button.className = 'primary';
    const status = document.createElement('span');
    status.className = 'codex-setup-status';
    status.setAttribute('role', 'status');
    box.append(button, status);
    container.append(box);
    syncSetup();

    button.onclick = async () => {
      if (setupBusy) return;
      const module = chooseModule ? select.value : 'telegram';
      setupBusy = true;
      status.textContent = 'Открываю Codex…';
      syncSetup();
      try {
        const result = await window.taskbotSetupRequest(module);
        const app = result.terminal === 'iterm' ? 'iTerm2' : 'Terminal';
        status.textContent = result.action === 'focused'
          ? 'Вернул тебя в сессию настройки.'
          : 'Сессия настройки открыта в ' + app + '.';
      } catch (error) {
        status.textContent = error.message || 'Не удалось открыть сессию настройки.';
      } finally {
        setupBusy = false;
        syncSetup();
      }
    };
  }

  const autoHelp = document.createElement('dialog');
  autoHelp.id = 'auto-help';
  autoHelp.className = 'confirm';
  autoHelp.setAttribute('aria-labelledby', 'auto-help-title');
  autoHelp.innerHTML = `
    <div class="auto-help-header">
      <h2 id="auto-help-title" tabindex="-1">Автоматизация Auto</h2>
      <form method="dialog"><button type="submit" class="ghost" aria-label="Закрыть справку">✕</button></form>
    </div>
    <p>Auto добавляет рабочие инструкции к задаче при запуске Codex. Агент также учитывает AGENTS.md, скиллы проекта и правила согласования.</p>
    <details id="codex-setup-menu">
      <summary>Настройка с Codex</summary>
      <p>Выбери раздел, чтобы открыть отдельную сессию настройки.</p>
    </details>
    <section id="auto-help-settings" aria-labelledby="auto-help-settings-title">
      <h3 id="auto-help-settings-title">Для новых задач</h3>
      <label class="auto-option">
        <input type="checkbox" id="auto-help-default">
        <span>Включать Auto по умолчанию</span>
      </label>
      <p>У каждой задачи есть свой переключатель Auto. Изменение по умолчанию действует на вновь созданные задачи.</p>
      <p id="auto-help-status" role="status"></p>
    </section>
    <section aria-labelledby="auto-help-stages">
      <h3 id="auto-help-stages">Как агент работает с задачей</h3>
      <ol>
        <li><strong>Разбирается.</strong> Читает задачу и правила проекта, воспроизводит проблему и ищет причину.</li>
        <li><strong>Выполняет.</strong> Согласует план, если это нужно, затем делает разрешённые изменения.</li>
        <li><strong>Проверяет.</strong> Повторяет исходные шаги, проверяет регрессии и сообщает результат или конкретный блокер.</li>
      </ol>
      <p>Например, для задачи «Почини загрузку файлов» агент сначала воспроизведёт ошибку, затем исправит её и повторит загрузку.</p>
    </section>
    <section aria-labelledby="auto-help-skills">
      <h3 id="auto-help-skills">Встроенные инструкции</h3>
      <dl>
        <dt>root-first</dt><dd>Поиск причины и план для сложных задач.</dd>
        <dt>full-loop</dt><dd>Рабочий цикл от разбора до проверки.</dd>
        <dt>finish-task</dt><dd>Доведение задачи до результата или блокера.</dd>
        <dt>review</dt><dd>Самопроверка правок и рисков регрессий.</dd>
        <dt>taskbot-ping</dt><dd>Ожидания событий и уведомления по явному запросу.</dd>
      </dl>
    </section>
    <p class="auto-help-note">Изменение Auto учитывается при следующем запуске агента. Открытые вкладки продолжают работу. В истории возобновлённой сессии прежние инструкции могут сохраниться.</p>
  `;
  document.body.append(autoHelp);
  const setupMenu = byId('codex-setup-menu');
  setupControls(setupMenu, true);
  setupMenu.addEventListener('toggle', () => { if (setupMenu.open) void refreshSetup(); });
  const setupChannel = byId('notifications-setup');
  if (setupChannel) {
    setupControls(setupChannel);
    const channelDetails = setupChannel.closest('details');
    channelDetails?.addEventListener('toggle', () => { if (channelDetails.open) void refreshSetup(); });
  }
  window.addEventListener('focus', () => {
    if (setupMenu.open || setupChannel?.closest('details')?.open || byId('tik-telegram')) void refreshSetup();
  });
  const autoDefault = byId('auto-help-default');
  const autoStatus = byId('auto-help-status');
  let autoSaving = false, autoHelpLoad = 0;
  window.openAutoHelp = async () => {
    if (autoHelp.open || dialog.open || autoSaving) return;
    const loadId = ++autoHelpLoad;
    const fromTour = !tour.hidden;
    byId('auto-help-settings').hidden = fromTour;
    autoDefault.disabled = true;
    autoStatus.textContent = fromTour ? '' : 'Загружаю настройку…';
    autoHelp.showModal();
    byId('auto-help-title').focus();
    if (fromTour) return;
    try {
      const settings = await api();
      if (!autoHelp.open || loadId !== autoHelpLoad) return;
      autoDefault.checked = settings.auto_default !== false;
      autoStatus.textContent = '';
      autoDefault.disabled = false;
    } catch (err) {
      if (autoHelp.open && loadId === autoHelpLoad) autoStatus.textContent = err.message;
    }
  };
  autoHelp.onkeydown = event => event.stopPropagation();
  autoDefault.onchange = async () => {
    const checked = autoDefault.checked;
    autoSaving = autoDefault.disabled = true;
    autoStatus.textContent = 'Сохраняю…';
    try {
      const updated = await api({auto_default:checked});
      if (profile) profile.auto_default = updated.auto_default;
      autoStatus.textContent = 'Сохранено.';
    } catch (err) {
      autoDefault.checked = !checked;
      autoStatus.textContent = err.message;
    } finally {
      autoSaving = autoDefault.disabled = false;
    }
  };

  function error(e) {
    byId('tik-error').textContent = e.message;
    byId('tik-error').hidden = false;
    layout();
  }
  function note(text) {
    const small = document.createElement('small');
    small.textContent = text;
    extra.append(small);
    return small;
  }
  function input(value, label, limit) {
    const field = document.createElement('input');
    field.value = value;
    field.placeholder = label;
    field.setAttribute('aria-label', label);
    field.maxLength = limit;
    field.autocomplete = 'off';
    extra.append(field);
    return field;
  }
  async function skills() {
    const ticket = ++skillTicket;
    const project = byId('project').value;
    if (!project) return note('Выбери один проект, чтобы проверить его инструкции.');
    const msg = note('Ищу инструкции проекта…');
    try {
      const res = await fetch('/api/onboarding/workspace?project='+encodeURIComponent(project));
      if (!res.ok) throw Error();
      const data = await res.json();
      if (ticket !== skillTicket) return;
      const hints = [data.rules && 'AGENTS.md', ...data.skills.slice(0, 2)].filter(Boolean);
      if (data.skills.length > 2) hints.push('ещё '+(data.skills.length-2));
      msg.textContent = !data.available ? 'Рабочая папка пока недоступна.' : hints.length ?
        'В проекте есть ' + hints.join(', ') + '. Codex подберёт нужные инструкции по задаче.' :
        'Локальных скиллов и AGENTS.md нет. Можно работать и без них.';
    } catch { msg.textContent = 'Не удалось проверить папку проекта.'; }
  }
  async function folderRequest(body) {
    const response = await fetch('/api/onboarding/folder', {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)
    });
    const data = await response.json();
    if (!response.ok) throw Error(data.error || 'Не удалось выбрать папку.');
    return data;
  }
  function revealFolder() {
    const field = byId('tik-path');
    if (field && field !== document.activeElement) field.scrollLeft = field.scrollWidth;
  }

  function telegramGuide() {
    const guide = document.createElement('div');
    guide.id = 'tik-telegram';
    extra.append(guide);
    setupControls(guide);
    const hint = document.createElement('p');
    hint.className = 'muted';
    hint.textContent = 'Подключение можно пропустить. Codex проведёт тебя через BotFather. Токен вводится в скрытом поле macOS.';
    guide.append(hint);
    void refreshSetup();
  }
  const dialog = document.createElement('dialog');
  dialog.id = 'folder-dialog';
  dialog.className = 'confirm';
  dialog.setAttribute('aria-labelledby', 'folder-title');
  dialog.innerHTML = `
    <form>
      <strong id="folder-title">Добавить проект</strong>
      <label for="folder-path">Папка проекта</label>
      <div class="folder-row">
        <input id="folder-path" placeholder="~/Projects/my-project" required maxlength="4096" spellcheck="false" autocomplete="off">
        <button type="button" id="folder-browse" class="ghost">Обзор…</button>
      </div>
      <label for="folder-name">Название проекта</label>
      <input id="folder-name" placeholder="По имени папки" maxlength="180" autocomplete="off">
      <small id="folder-note"></small>
      <div id="folder-error" role="alert"></div>
      <div class="folder-row folder-actions">
        <button type="button" class="ghost" id="folder-cancel">Отмена</button>
        <button type="submit" class="primary" id="folder-add">Добавить</button>
      </div>
    </form>`;
  document.body.append(dialog);
  const pathInput = byId('folder-path'), nameInput = byId('folder-name');
  const browse = byId('folder-browse'), submit = byId('folder-add'), problem = byId('folder-error');
  const projectSelect = byId('project');
  let customName = false;
  const basename = path => path.trim().split('/').filter(Boolean).pop() || '';
  function updateName() {
    problem.textContent = '';
    pathInput.title = pathInput.value;
    if (!customName) nameInput.value = basename(pathInput.value).slice(0,180);
    submit.disabled = !pathInput.value.trim();
  }
  function openFolder(path = '') {
    if (dialog.open) return;
    customName = false;
    pathInput.value = path;
    updateName();
    dialog.showModal();
    if (path) nameInput.select();
    else pathInput.focus();
    pathInput.scrollLeft = pathInput.scrollWidth;
  }
  window.addEventListener('taskbot:choose-folder', () => openFolder());
  pathInput.oninput = updateName;
  pathInput.onblur = () => requestAnimationFrame(() => {
    if (document.activeElement !== pathInput) pathInput.scrollLeft = pathInput.scrollWidth;
  });
  nameInput.oninput = () => {
    customName = !!nameInput.value.trim();
    problem.textContent = '';
  };
  byId('folder-cancel').onclick = () => dialog.close();
  dialog.oncancel = event => { if (submit.dataset.saving) event.preventDefault(); };
  dialog.onkeydown = event => event.stopPropagation();
  browse.onclick = async () => {
    browse.disabled = submit.disabled = true;
    pathInput.readOnly = true;
    problem.textContent = '';
    try {
      const {path} = await folderRequest({choose:true});
      if (path && dialog.open) {
        pathInput.value = path;
        updateName();
        pathInput.scrollLeft = pathInput.scrollWidth;
        nameInput.select();
      }
    } catch (err) { problem.textContent = err.message; }
    finally {
      browse.disabled = pathInput.readOnly = false;
      submit.disabled = !pathInput.value.trim();
    }
  };
  dialog.querySelector('form').onsubmit = async event => {
    event.preventDefault();
    if (submit.disabled || browse.disabled) return;
    const path = pathInput.value.trim();
    if (!path) return;
    const name = nameInput.value.trim();
    submit.dataset.saving = '1';
    for (const control of event.target.elements) control.disabled = true;
    try {
      const detail = await folderRequest(customName && name ? {path,name} : {path});
      dialog.close();
      window.dispatchEvent(new CustomEvent('taskbot:folder', {detail}));
    } catch (err) { problem.textContent = err.message; }
    finally {
      delete submit.dataset.saving;
      for (const control of event.target.elements) control.disabled = false;
    }
  };
  function folderControls() {
    const field = input(projectSelect.dataset.path || '', '~/Documents/проект', 4096);
    field.id = 'tik-path';
    field.setAttribute('aria-label','Путь к папке проекта');
    field.spellcheck = false;
    field.onblur = () => requestAnimationFrame(revealFolder);
    requestAnimationFrame(revealFolder);
    field.title = field.value;
    field.oninput = () => { field.title = field.value; };
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'ghost';
    button.id = 'tik-choose';
    button.textContent = 'Выбрать папку…';
    extra.append(button);
    button.onclick = () => openFolder(field.value === projectSelect.dataset.path ? '' : field.value);
  }
  byId('project').addEventListener('change', () => {
    const field = byId('tik-path');
    if (field) {
      field.title = field.value = byId('project').dataset.path || '';
      requestAnimationFrame(revealFolder);
    }
  });
  function show(step) {
    index = step;
    skillTicket++;
    const [id, title, copy, next] = steps[index];
    tour.hidden = false;
    byId('tik-error').hidden = true;
    byId('tik-count').textContent = (index+1)+' из '+steps.length;
    byId('tik-dots').replaceChildren(...steps.map((_, i) => {
      const dot = document.createElement('i');
      dot.className = i === index ? 'here' : i < index ? 'past' : '';
      return dot;
    }));
    byId('tik-title').textContent = title;
    byId('tik-copy').textContent = copy;
    byId('tik-back').hidden = index === 0;
    byId('tik-skip').hidden = index === steps.length-1;
    byId('tik-next').textContent = next || 'Дальше →';
    extra.replaceChildren();
    sample.hidden = index !== 6;
    notice.open = index === 4 || openBefore;
    if (index === 0) input(profile.alias, 'Имя или псевдоним · необязательно', 60);
    if (index === 1) {
      if (profile.alias) byId('tik-title').textContent = profile.alias + ', выбери проект';
      folderControls();
    }
    if (index === 2) {
      const {codex, iterm, orca} = profile.tools;
      if (byId('agent-terminal').querySelector('[value="orca"]').disabled)
        byId('tik-copy').textContent = 'Эта папка открывается в iTerm2. Чтобы использовать Orca, добавь в неё проект.';
      note([codex && 'Codex CLI', iterm && 'iTerm2', orca && 'Orca'].filter(Boolean).join('  ·  ') || 'Инструменты не найдены');
      if (iterm) {
        note('Нажми на тему, чтобы установить её для новых вкладок Codex. Выбор сохранится сразу. Вернуть исходный вид можно в меню «Тема».');
        window.dispatchEvent(new CustomEvent('taskbot:terminal-styles', {detail:extra}));
      }
      if (!codex) note('Для запуска агента установи Codex CLI и выполни codex login.');
      if (!iterm && !orca) note('Для кнопки «Агент» понадобится iTerm2 или Orca.');
    }
    if (index === 3) {
      const mode = document.createElement('select');
      mode.setAttribute('aria-label','Режим новых сессий');
      for (const [key, label] of [['project','По правилам проекта'],['plan','Сначала согласовать план'],['execute','Выполнить и проверить']]) {
        mode.add(new Option(label, key));
      }
      mode.value = profile.autonomy;
      extra.append(mode);
      const autoOption = document.createElement('label');
      autoOption.className = 'auto-option';
      autoOption.innerHTML = '<input type="checkbox" id="tik-auto-default"><span>Включать Auto для новых задач</span>';
      extra.append(autoOption);
      byId('tik-auto-default').checked = profile.auto_default !== false;
      const autoWhy = document.createElement('button');
      autoWhy.type = 'button';
      autoWhy.className = 'link auto-why';
      autoWhy.textContent = 'Как работает Auto';
      autoWhy.onclick = () => void window.openAutoHelp();
      extra.append(autoWhy);
      void skills();
    }
    if (index === 4) {
      note('Выбор каналов сохраняется сразу.');
      telegramGuide();
    }
    if (index === 5) input(demo || 'Проверить загрузку файлов', 'Текст учебной задачи', 140);
    if (index === 6) {
      sample.querySelector('b').textContent = demo || 'Проверить загрузку файлов';
      byId('tik-copy').textContent = 'В реальной задаче кнопка «Агент» откроет Codex в '+nameOfTerminal()+
        ' с описанием и вложениями. Нажми на учебную кнопку, чтобы увидеть пример без запуска.';
    }
    if (index === 8 && profile.alias) byId('tik-title').textContent = 'Готово, '+profile.alias+'!';
    anchor = byId(id);
    if (id === 'pings') anchor = anchor.closest('section');
    if (anchor.offsetHeight > innerHeight * .55) {
      if (id === 'pings') anchor = anchor.querySelector('h2');
      if (id === 'notifications-panel') anchor = notice;
    }
    if (!anchor.getClientRects().length) anchor = byId('chat-form');
    const r = anchor.getBoundingClientRect();
    if (!anchor.closest('header') && (r.top < document.querySelector('header').offsetHeight+10 || r.bottom > innerHeight-10)) {
      anchor.scrollIntoView({block:'center', behavior:'instant'});
    }
    byId('tik-inner').scrollTop = 0;
    layout();
    requestAnimationFrame(() => tour.classList.add('moving'));
    byId('tik-title').focus({preventScroll:true});
  }
  async function go(step, status='active') {
    if (busy) return;
    busy = true;
    const patch = {status, step};
    if (status === 'active' && index === 0) patch.alias = extra.querySelector('input').value.trim();
    if (status === 'active' && index === 3) {
      patch.autonomy = extra.querySelector('select').value;
      patch.auto_default = byId('tik-auto-default').checked;
    }
    if (index === 5) demo = extra.querySelector('input').value.trim();
    try {
      if (index === 1 && step === 2 && status === 'active') {
        const path = byId('tik-path').value.trim();
        if (path && path !== byId('project').dataset.path) {
          openFolder(path);
          return;
        }
      }
      profile = await api(patch);
      if (status === 'active') return show(step);
      localTour(false);
      tour.hidden = true;
      tour.classList.remove('moving');
      sample.hidden = true;
      notice.open = openBefore;
      if (status === 'done') {
        window.scrollTo(0, 0);
        byId('chat-input').focus({preventScroll:true});
      } else {
        window.scrollTo(0, initialY);
        start.focus({preventScroll:true});
      }
    } catch (err) { error(err); } finally { busy = false; }
  }
  async function begin(manual) {
    if (!tour.hidden || busy || start.disabled) return;
    busy = true;
    try {
      profile = await api();
      if (!manual && ((profile.status === 'active' && !localTour() && profile.has_tasks) ||
        profile.status === 'skipped' || profile.status === 'done' ||
        (profile.has_tasks && profile.status === 'new') || document.hidden)) return;
      localTour(true);
      initialY = scrollY;
      openBefore = notice.open;
      demo = '';
      show(manual === 'folder' ? 1 : manual === 'iterm' ? 2 : manual === 'telegram' ? 4 : profile.status === 'active' ? clamp(profile.step, 0, steps.length-1) : 0);
    } catch (err) {
      if (manual) window.alert('Тик не смог загрузить настройки. Проверь подключение к TaskBot.');
    } finally { busy = false; }
  }
  function ready() {
    if (!autoChecked && !start.disabled && !document.hidden) {
      autoChecked = true;
      const url = new URL(location.href);
      const mode = url.searchParams.get('tour');
      const manual = ['folder','telegram','iterm'].includes(mode) ? mode : mode === '1';
      if (manual) {
        url.searchParams.delete('tour');
        history.replaceState(history.state,'',url);
      }
      void begin(manual);
    } else layout();
  }
  start.onclick = () => begin(true);
  byId('tik-skip').onclick = () => go(index,'skipped');
  byId('tik-back').onclick = () => go(index-1);
  byId('tik-next').onclick = () => index === steps.length-1 ? go(index,'done') : go(index+1);
  sample.querySelector('button').onclick = () => {
    byId('tik-title').textContent = 'Вот как стартует агент';
    byId('tik-copy').textContent = 'Codex сначала изучит проект и описание задачи. В реальной сессии он покажет первые результаты прямо в терминале.';
    layout();
  };
  const allowed = node => {
    if (autoHelp.open) return autoHelp.contains(node);
    if (dialog.open) return dialog.contains(node);
    return place.contains(node) || (index === 6 && sample.contains(node)) ||
      ([1,2,4].includes(index) && anchor.contains(node) && !node.closest('#notifications-test,#notifications-list,#notifications-read-all'));
  };
  document.addEventListener('pointerdown', e => {
    if (!tour.hidden && !allowed(e.target)) e.preventDefault();
  }, true);
  document.addEventListener('click', e => {
    if (tour.hidden || allowed(e.target)) return;
    e.preventDefault();
    e.stopImmediatePropagation();
  }, true);
  document.addEventListener('keydown', e => {
    if (tour.hidden || dialog.open || autoHelp.open) return;
    if (e.key === 'Escape') {
      e.preventDefault(); e.stopImmediatePropagation(); void go(index, 'skipped');
    } else if (e.key === 'Tab') {
      const controls = [...document.querySelectorAll('button,input,select,summary,a[href]')]
        .filter(n => allowed(n) && !n.disabled && n.getClientRects().length);
      const pos = controls.indexOf(document.activeElement);
      e.preventDefault();
      controls[(pos + (e.shiftKey ? -1 : 1) + controls.length) % controls.length]?.focus({preventScroll:true});
    } else if (e.key === 'Enter' && (e.target.matches('#tik-extra input,#tik-title'))) {
      e.preventDefault(); byId('tik-next').click();
    } else if ((!allowed(e.target) && !e.metaKey && !e.ctrlKey && !e.altKey) || (e.key==='/' && !e.target.matches('input'))) {
      e.preventDefault(); e.stopImmediatePropagation();
    }
  }, true);
  const observer = new ResizeObserver(layout);
  observer.observe(place);
  observer.observe(byId('layout'));
  window.addEventListener('resize', () => { layout(); revealFolder(); });
  window.addEventListener('scroll',layout,true);
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && !autoChecked) ready();
  });
  window.addEventListener('taskbot:ready',ready);
  ready();
})();
