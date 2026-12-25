(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const start = byId('tik-start');
  const tour = document.createElement('div');
  tour.id = 'tik-tour';
  tour.hidden = true;
  tour.innerHTML = `
    <div id="tik-light" class="tik-light"></div>
    <div id="tik-place" class="tik-place">
      <img id="tik-bird" class="tik-bird" alt="" src="/onboarding/tik.png">
      <section id="tik-card" class="tik-card" role="dialog" aria-labelledby="tik-title" aria-describedby="tik-copy">
        <div id="tik-inner" class="tik-inner">
          <div id="tik-head"><span id="tik-dots" aria-hidden="true"></span><span id="tik-count"></span></div>
          <div aria-live="polite"><h2 id="tik-title" tabindex="-1"></h2><p id="tik-copy"></p></div>
          <div id="tik-extra"></div>
          <p id="tik-error" role="alert" hidden></p>
          <div id="tik-foot">
            <button type="button" class="ghost" id="tik-back" aria-label="Назад">←</button>
            <button type="button" class="link" id="tik-skip">Завершить тур</button>
            <button type="button" id="tik-next"></button>
          </div>
        </div>
      </section>
    </div>`;
  document.body.append(tour);
  const sample = document.createElement('div');
  sample.id = 'tik-lesson';
  sample.hidden = true;
  sample.className = 'task';
  sample.innerHTML = `
    <div class="main">
      <div class="head"><span class="task-id">Учебная задача</span><b class="task-title"></b></div>
      <div class="details"></div>
      <div class="chips"><span class="artifact-create">Создать артефакт</span></div>
    </div>
    <div class="agent-actions">
      <button type="button" class="agent" aria-label="Агент · учебный пример">
        <svg class="ico" viewBox="0 0 16 16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="10" height="10" rx="1.5"/><path d="m5.6 6.4 2 1.6-2 1.6M8.8 10.2h1.8"/></svg>
        <span>Агент</span>
      </button>
      <span class="task-switch task-auto" aria-hidden="true">Auto<span class="track"></span></span>
    </div>`;
  const lessonAgent = sample.querySelector('.agent');
  function showLesson(artifact) {
    const [title, ...lines] = (demo || byId('chat-example-text').textContent).trim().split(/\r?\n/);
    sample.querySelector('.task-title').textContent = title.slice(0, 120);
    const details = sample.querySelector('.details');
    details.textContent = lines.filter(line => line.trim() && !/^https?:\/\//i.test(line.trim())).join(' ').slice(0, 380);
    details.hidden = !details.textContent;
    sample.querySelector('.task-switch').setAttribute('aria-checked', String(profile.auto_default !== false));
    lessonAgent.classList.toggle('on', artifact);
    lessonAgent.setAttribute('aria-disabled', String(artifact));
    lessonAgent.tabIndex = artifact ? -1 : 0;
    sample.querySelector('.artifact-create').classList.toggle('highlight', artifact);
  }
  byId('chat-panel').after(sample);
  const place = byId('tik-place'), light = byId('tik-light'), extra = byId('tik-extra');
  const notice = document.querySelector('.notice-settings');
  const nameOfTerminal = () => byId('agent-terminal').selectedOptions[0]?.textContent || 'терминале';
  let profile, index = 0, busy = false, anchor, autoChecked = false, openBefore, initialY;
  let demo = '';
  const steps = [
    null, // Шаг 0 оставлен для совместимости с сохранённым прогрессом.
    ['project-box', 'Выбери проект', 'Привет, я Тик! Выбери проект на верхней панели или укажи папку, в которой будет работать Codex.'],
    ['agent-terminal-box', 'Где открыть Codex?', 'На верхней панели выбери, где открывать сессии Codex. Проверь выбранный терминал перед запуском.'],
    ['project-box', 'Как начнём работу?', 'Выбери, как агенту начинать работу. Auto добавляет инструкции при запуске и восстановлении сессии. У каждой задачи есть свой переключатель. Для мержа и релиза нужно отдельное подтверждение.'],
    ['notifications-panel', 'Где получать уведомления?', 'Уведомления всегда видны в панели TaskBot. В разделе «Каналы» можно включить баннеры macOS.'],
    ['chat-example', 'Как поставить задачу', 'TaskBot AI — основное поле для постановки задач. Напиши, что уже готово, что нужно сделать и как проверить результат. Если есть PR или карточка, добавь ссылку. Пример ниже можно менять — он останется в обучении.', 'К карточке →'],
    ['tik-lesson', 'Как запустить агента', '', 'Дальше →'],
    ['pings', 'Как поставить пинг', 'Пинг удобнее поставить прямо в чате агента. Если PR уже обсуждали, напиши «Сообщи, когда этот PR смержат». Можно и через TaskBot AI — добавь к просьбе ссылку на PR. Пинг появится в разделе «Активные пинги».'],
    ['chat-form', 'Можно начинать!', 'Проверь проект и напиши первую задачу в TaskBot AI. Если что-то забыл, нажми на меня вверху и выбери «Режим подсказок». Наведи курсор на кнопку, и я объясню, что она делает.', 'В чат →'],
    ['project-box', 'Адаптация скиллов под проект', 'В Auto пять кастомных скиллов TaskBot. Codex адаптирует их под правила и тесты проекта. Ты выбираешь, что сохранить. Скиллы проекта и личные инструкции остаются в приоритете.'],
    ['auto-help-btn', 'Модели Codex', 'Выбери модель и уровень мышления для основной сессии и отдельно для сабагентов.'],
    ['tik-lesson', 'Как создать артефакт', 'В рабочей карточке нажми «Создать артефакт». Запрос уйдёт в чат агента этой задачи. Агент соберёт описание, решения и результаты проверок на одной странице. Ссылка на неё сохранится в этой же карточке под описанием.'],
  ];
  // Номера уже сохранены в профилях. Порядок показа меняется независимо от них.
  const SKILLS = 9, MODELS = 10, ARTIFACT = 11;
  const order = [1, 2, MODELS, 3, SKILLS, 4, 5, 6, ARTIFACT, 7, 8];
  let skillsOnly = false;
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
    positionTik(anchor, place, light);
  }
  function positionTik(anchor, place, light) {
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
  const selectedProject = () => byId('project').value;

  function syncSetup() {
    for (const box of document.querySelectorAll('.codex-setup')) {
      const module = box.querySelector('select')?.value ?? 'telegram';
      const button = box.querySelector('button');
      button.disabled = setupBusy || (module === 'automation' && !selectedProject());
      button.textContent = module === 'telegram'
        ? telegramConnected ? 'Проверить Telegram' : 'Подключить Telegram'
        : 'Открыть Codex';
    }
    const launch = byId('tik-skills-launch');
    if (launch) launch.disabled = setupBusy || !selectedProject();
    profileSetup.disabled = setupBusy || profileBusy || !profileProject;
  }

  function refreshSetup() {
    setupRequest ??= window.taskbotSetupRequest()
      .then(state => { telegramConnected = state.telegram === true; })
      .catch(() => {})
      .finally(() => { setupRequest = null; syncSetup(); });
    return setupRequest;
  }

  async function launchSetup(module, status) {
    if (setupBusy) return;
    setupBusy = true;
    status.textContent = 'Открываю Codex…';
    syncSetup();
    try {
      const result = await window.taskbotSetupRequest(module);
      const app = result.terminal === 'iterm' ? 'iTerm2' : 'Terminal';
      status.textContent = result.action === 'focused'
        ? 'Вернул тебя в сессию настройки.'
        : 'Сессия настройки открыта в ' + app + '.';
      if (module === 'automation') status.textContent += status.closest('#tik-extra')
        ? ' Когда Codex закончит, нажми «Проверить черновик и версии».'
        : ' Когда Codex подготовит черновик, нажми «Перечитать черновик».';
      return true;
    } catch (error) {
      status.textContent = error.message || 'Не удалось открыть сессию настройки.';
    } finally {
      setupBusy = false;
      syncSetup();
    }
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

    button.onclick = () => void launchSetup(chooseModule ? select.value : 'telegram', status);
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
    <p>Когда у задачи включён Auto, TaskBot передаёт её рабочие инструкции при запуске или восстановлении Codex. Агент также учитывает AGENTS.md и правила согласования.</p>
    <p>Даже с Auto агент должен остановиться перед мержем каждого PR, релизом или деплоем и запросить твоё подтверждение. Успешные проверки и одобрение ревьюера его не заменяют.</p>
    <section id="auto-model-settings" aria-labelledby="auto-model-title">
      <h3 id="auto-model-title">Модели Codex</h3>
      <p class="auto-profile-source-note">Настройки действуют при запуске и восстановлении сессии, даже если Auto выключен. Для сабагентов TaskBot передаёт выбор как инструкцию Codex. Правила проекта имеют приоритет.</p>
      <div class="auto-profile-actions"><button type="button" id="auto-model-switch" hidden></button></div>
      <p id="auto-model-locked" class="auto-profile-source-note" hidden></p>
      <form id="auto-model-form" hidden>
        <div class="auto-model-grid">
          <label>Модель сессии<select id="auto-model-session" required></select></label>
          <label>Уровень мышления сессии<select id="auto-model-session-effort" required></select></label>
          <label>Модель сабагентов<select id="auto-model-agent" required></select></label>
          <label>Уровень мышления сабагентов<select id="auto-model-agent-effort" required></select></label>
        </div>
        <div class="auto-profile-actions" id="auto-model-actions">
          <button type="submit" id="auto-model-save" class="primary">Сохранить модели</button>
          <button type="button" id="auto-model-reset">Сбросить модели</button>
        </div>
      </form>
      <p class="auto-profile-source-note" id="auto-model-status" role="status"></p>
    </section>
    <section class="auto-profile" aria-labelledby="auto-profile-title">
      <div class="auto-profile-header">
        <h3 id="auto-profile-title">Инструкции проекта</h3>
        <button type="button" class="primary" id="auto-profile-setup" title="Открыть в Codex настройку скиллов выбранного проекта" hidden>Адаптировать скиллы под проект</button>
      </div>
      <p id="auto-profile-project"></p>
      <p id="auto-profile-updated" role="status" hidden></p>
      <p id="auto-profile-setup-status" role="status"></p>
      <div id="auto-profile-sources" hidden>
        <p>Выбор источников в основной папке проекта</p>
        <ul id="auto-profile-source-list"></ul>
        <p class="auto-profile-source-note">Auto сначала ищет скилл в рабочей копии задачи и основной папке проекта, затем проверяет личный скилл, файл, созданный TaskBot, и встроенную инструкцию.</p>
      </div>
      <div id="auto-profile-controls" hidden>
        <p id="auto-profile-instructions">Codex адаптирует пять собственных скиллов TaskBot под проект. Выбранные версии сохраняются на этом Mac вне репозитория.</p>
        <div class="auto-profile-actions">
          <button type="button" id="auto-profile-reload">Перечитать черновик</button>
        </div>
      </div>
      <p id="auto-profile-status" role="status"></p>
      <p id="auto-profile-warning" role="status"></p>
      <p id="auto-profile-selection" hidden>Отметь скиллы, которые хочешь создать или обновить. Раскрой каждый скилл, чтобы прочитать полный текст обеих версий.</p>
      <div id="auto-profile-comparison"></div>
      <div class="auto-profile-actions" id="auto-profile-save" hidden>
        <button type="button" id="auto-profile-generate" class="primary" hidden>Сохранить и подключить скиллы</button>
        <button type="button" id="auto-profile-apply" hidden>Применить дополнения ко всем встроенным</button>
        <button type="button" id="auto-profile-rollback" hidden>Вернуть предыдущую версию</button>
      </div>
    </section>
    <section id="auto-task-links" aria-labelledby="auto-task-links-title" hidden>
      <h3 id="auto-task-links-title">Где открыть задачу</h3>
      <p id="auto-task-links-current"></p>
      <p id="auto-task-links-draft"></p>
      <p class="auto-profile-source-note">Если ссылки нет, TaskBot откроет локальную страницу задачи с материалами.</p>
      <p id="auto-task-links-warning" class="auto-profile-source-note" role="status"></p>
      <div id="auto-task-links-actions" class="auto-profile-actions" hidden>
        <button type="button" id="auto-task-links-apply" hidden>Применить предложение</button>
        <button type="button" id="auto-task-links-rollback" hidden>Вернуть предыдущий режим</button>
      </div>
      <p id="auto-task-links-status" class="auto-profile-source-note" role="status"></p>
    </section>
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
    <section>
      <h3>Артефакт задачи</h3>
      <p>Открой чат задачи через «Агент». Когда агент свободен, нажми «Создать артефакт» или попроси об этом прямо в чате. Артефакт подготовит текущая модель чата, даже если Auto выключен.</p>
      <p class="auto-profile-source-note">Агент сверит карточку с доступной историей обсуждения, решениями и результатами проверок. Ссылка появится в задаче. При обновлении старая версия доступна до успешного сохранения новой.</p>
    </section>
    <details class="auto-profile-templates">
      <summary>Встроенные инструкции</summary>
      <div id="auto-profile-templates"></div>
    </details>
    <p class="auto-help-note">Изменение Auto учитывается при следующем запуске агента. Открытые вкладки продолжают работу. В истории возобновлённой сессии прежние инструкции могут сохраниться.</p>
  `;
  document.body.append(autoHelp);
  const profileSetup = byId('auto-profile-setup');
  const profileReload = byId('auto-profile-reload');
  const profileGenerate = byId('auto-profile-generate');
  const profileApply = byId('auto-profile-apply');
  const profileRollback = byId('auto-profile-rollback');
  const profileStatus = byId('auto-profile-status');
  const taskLinksSection = byId('auto-task-links');
  const taskLinksApply = byId('auto-task-links-apply');
  const taskLinksRollback = byId('auto-task-links-rollback');
  const taskLinksStatus = byId('auto-task-links-status');
  const skillNames = ['root-first', 'full-loop', 'finish-task', 'review', 'taskbot-ping'];
  const sourceLabels = {project: 'Проект', personal: 'Личный скилл', generated: 'Создан TaskBot', builtin: 'Встроенный'};
  let profileProject = '', profileData = null, profileBusy = false;
  let profileSelection = new Set();

  function availableProfileSkills() {
    return skillNames.filter(skill => {
      const kind = profileData?.sources?.[skill]?.kind;
      return (kind === 'builtin' || kind === 'generated') && Boolean(profileData.draft && profileData.preview?.[skill]);
    });
  }

  function protectedProfile(data = profileData) {
    return skillNames.every(skill => ['project', 'personal'].includes(data?.sources?.[skill]?.kind));
  }

  function describeTaskLinks(id, heading, mode, emptyLabel) {
    const row = byId(id);
    const label = document.createElement('strong');
    label.textContent = heading;
    row.replaceChildren(label, ' · ' + (mode?.label || emptyLabel));
    if (mode?.template) {
      const template = document.createElement('code');
      template.textContent = mode.template;
      row.append(template);
    }
  }

  function renderTaskLinks() {
    const links = profileData?.taskLinks;
    taskLinksSection.hidden = !profileProject || profileProject !== selectedProject() || protectedProfile() || !links;
    if (taskLinksSection.hidden) return;

    describeTaskLinks('auto-task-links-current', 'Текущий режим', links.current, 'Локальная страница задачи');
    describeTaskLinks('auto-task-links-draft', 'Предложение Codex', links.draft, 'Пока нет');
    byId('auto-task-links-warning').textContent = links.warning || '';
    taskLinksApply.hidden = !links.draft;
    taskLinksRollback.hidden = !links.rollback;
    taskLinksApply.disabled = taskLinksRollback.disabled = profileBusy;
    byId('auto-task-links-actions').hidden = taskLinksApply.hidden && taskLinksRollback.hidden;
  }

  function skillDetails(title) {
    const details = document.createElement('details');
    const summary = document.createElement('summary');
    summary.textContent = title;
    details.append(summary);
    return details;
  }

  function skillText(text) {
    const pre = document.createElement('pre');
    pre.textContent = text;
    pre.tabIndex = 0;
    return pre;
  }

  function renderProfileSources(sources) {
    const section = byId('auto-profile-sources');
    const list = byId('auto-profile-source-list');
    list.replaceChildren();
    section.hidden = !sources;
    if (!sources) return;

    for (const skill of skillNames) {
      const source = sources[skill];
      if (!source) continue;
      const item = document.createElement('li');
      const name = document.createElement('strong');
      name.textContent = skill;
      item.append(name, ` · ${sourceLabels[source.kind]} · `);
      const path = document.createElement('code');
      path.title = source.path;
      path.textContent = source.kind === 'generated' ? skill + '/SKILL.md' : source.path;
      item.append(path);
      list.append(item);
    }
  }

  function skillUpdate(data) {
    if (!data?.updatedAt) return '';
    const date = new Date(data.updatedAt);
    const minutes = Math.max(0, Math.floor((Date.now() - date.getTime()) / 60000));
    const unit = minutes < 60 ? 'minute' : minutes < 1440 ? 'hour' : 'day';
    const ago = minutes ? new Intl.RelativeTimeFormat('ru').format(-Math.floor(minutes /
      (unit === 'day' ? 1440 : unit === 'hour' ? 60 : 1)), unit) : 'только что';
    return 'Скиллы Auto обновлены ' + ago + ' · ' + date.toLocaleString('ru-RU', {
      day:'2-digit', month:'2-digit', year:'numeric', hour:'2-digit', minute:'2-digit'
    });
  }

  function renderProfile() {
    const available = availableProfileSkills();
    const allProtected = protectedProfile();
    profileReload.disabled = profileBusy;
    const updated = byId('auto-profile-updated');
    updated.textContent = skillUpdate(profileData);
    updated.hidden = !updated.textContent;
    const existing = Boolean(profileData?.updatedAt || Object.keys(profileData?.files || {}).length);
    profileSetup.textContent = existing ? 'Обновить скиллы проекта' : 'Адаптировать скиллы под проект';
    profileGenerate.textContent = existing ? 'Применить обновления' : 'Сохранить и подключить скиллы';
    profileSetup.hidden = !profileProject || !profileData || allProtected || Boolean(available.length);
    profileReload.hidden = Boolean(existing && !available.length && !profileData?.warning && !byId('auto-profile-setup-status').textContent);
    byId('auto-profile-instructions').hidden = allProtected;
    byId('auto-profile-selection').hidden = !available.length;
    profileGenerate.hidden = !available.length;
    profileGenerate.disabled = profileBusy || !available.some(skill => profileSelection.has(skill));
    profileApply.hidden = !profileData?.draft || !skillNames.some(skill => profileData.sources?.[skill]?.kind === 'builtin');
    profileApply.disabled = profileBusy;
    profileRollback.hidden = !profileData?.rollback;
    profileRollback.disabled = profileBusy;
    byId('auto-profile-save').hidden = profileGenerate.hidden && profileApply.hidden && profileRollback.hidden;
    byId('auto-profile-warning').textContent = profileData?.warning || '';
    renderProfileSources(profileData?.sources);
    renderTaskLinks();
    syncSetup();

    const templates = byId('auto-profile-templates');
    const comparison = byId('auto-profile-comparison');
    templates.replaceChildren();
    comparison.replaceChildren();
    if (!profileData) return;

    for (const skill of skillNames) {
      const templateText = profileData.templates[skill] || 'Текст инструкции недоступен.';
      const template = skillDetails(skill);
      template.append(skillText(templateText));
      templates.append(template);

      const kind = profileData.sources?.[skill]?.kind;
      if (kind === 'project' || kind === 'personal') continue;
      const file = profileData.files?.[skill];
      const current = profileData.current?.[skill] || '';
      const draft = profileData.draft?.[skill] || '';
      const preview = available.includes(skill) ? profileData.preview[skill] : '';
      if (!file && !current && !draft) continue;

      const details = skillDetails(preview || (draft && draft !== current) ? skill + ' · сравнить версии' : skill);
      const versions = document.createElement('div');
      versions.className = 'auto-profile-versions';
      const texts = [[file ? 'Действующий SKILL.md' : 'Встроенная инструкция', file || templateText, file ? '' : current]];
      if (preview) texts.push(['Новый SKILL.md', preview]);
      else if (draft) texts.push(['Черновик дополнения', draft]);
      for (const [label, text, addition] of texts) {
        const version = document.createElement('div');
        const title = document.createElement('strong');
        title.textContent = label;
        version.append(title, skillText(text));
        if (addition) {
          const subtitle = document.createElement('strong');
          subtitle.textContent = 'Действующее дополнение';
          version.append(subtitle, skillText(addition));
        }
        versions.append(version);
      }
      details.append(versions);
      if (!preview) {
        comparison.append(details);
        continue;
      }

      const row = document.createElement('div');
      row.className = 'auto-profile-skill';
      const checkbox = document.createElement('input');
      checkbox.type = 'checkbox';
      checkbox.setAttribute('aria-label', 'Создать или обновить ' + skill);
      checkbox.checked = profileSelection.has(skill);
      checkbox.disabled = profileBusy;
      checkbox.onchange = () => {
        if (checkbox.checked) profileSelection.add(skill);
        else profileSelection.delete(skill);
        profileGenerate.disabled = !available.some(name => profileSelection.has(name));
      };
      row.append(checkbox, details);
      comparison.append(row);
    }
  }

  async function requestProfile(action) {
    if (profileBusy || (action && (!profileProject || profileProject !== selectedProject()))) return;
    const skills = action === 'generate' ? availableProfileSkills().filter(skill => profileSelection.has(skill)) : [];
    if (action === 'generate' && !skills.length) return;
    if (action === 'apply' && profileApply.hidden) return;
    const linksAction = action === 'apply-links' || action === 'rollback-links';
    if (linksAction && (taskLinksSection.hidden || (action === 'apply-links' ? taskLinksApply.hidden : taskLinksRollback.hidden))) return;
    profileBusy = true;
    const project = profileProject;
    const revision = profileData?.revision;
    const status = linksAction ? taskLinksStatus : profileStatus;
    status.textContent = linksAction ? 'Сохраняю режим открытия задачи…'
      : action ? 'Сохраняю инструкции…' : 'Загружаю инструкции…';
    if (!action) taskLinksStatus.textContent = '';
    renderProfile();
    try {
      profileData = action
        ? await window.taskbotAutoProfileRequest(project, action === 'generate' ? {action, revision, skills} : {action, revision})
        : await window.taskbotAutoProfileRequest(project);
      if (profileData.draft) byId('auto-profile-setup-status').textContent = '';
      if (!linksAction) profileSelection = new Set(availableProfileSkills());
      if (action === 'apply-links') taskLinksStatus.textContent = 'Режим открытия задачи обновлён.';
      else if (action === 'rollback-links') taskLinksStatus.textContent = 'Предыдущий режим восстановлен.';
      else if (action === 'generate') {
        const count = skillNames.filter(name => profileData.sources?.[name]?.kind === 'generated').length;
        profileStatus.textContent = 'Подключено скиллов TaskBot — ' + count + ' из ' + skillNames.length + '. Auto учтёт их при следующем запуске или восстановлении сессии.';
        byId('auto-profile-setup-status').textContent = '';
      }
      else if (action === 'apply') profileStatus.textContent = 'Встроенные дополнения обновлены.';
      else if (action === 'rollback') profileStatus.textContent = 'Предыдущая версия восстановлена.';
      else if (!project) profileStatus.textContent = '';
      else if (protectedProfile()) profileStatus.textContent = 'Все инструкции Auto уже предоставлены скиллами проекта или личными скиллами. Создавать файлы не требуется.';
      else if (profileData.draft) profileStatus.textContent = 'Черновик готов. Раскрой скиллы, чтобы сравнить версии.';
      else if (Object.keys(profileData.files || {}).length) profileStatus.textContent = 'Сохранённые скиллы подключены к Auto. Ниже можно прочитать действующие версии.';
      else if (profileData.current) profileStatus.textContent = 'Действующие дополнения. Черновика пока нет.';
      else profileStatus.textContent = 'Используются указанные выше источники. Черновика пока нет.';
    } catch (error) {
      if (!action) profileData = null;
      status.textContent = error.message || (linksAction
        ? 'Не удалось сохранить режим открытия задачи.'
        : 'Не удалось загрузить или сохранить инструкции.');
    } finally {
      profileBusy = false;
      renderProfile();
    }
  }

  profileSetup.onclick = () => {
    if (profileProject && profileProject === selectedProject()) {
      profileReload.hidden = false;
      void launchSetup('automation', byId('auto-profile-setup-status'));
    }
  };
  profileReload.onclick = () => void requestProfile();
  profileGenerate.onclick = () => void requestProfile('generate');
  profileApply.onclick = () => void requestProfile('apply');
  profileRollback.onclick = () => void requestProfile('rollback');
  taskLinksApply.onclick = () => void requestProfile('apply-links');
  taskLinksRollback.onclick = () => void requestProfile('rollback-links');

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
  const modelForm = byId('auto-model-form');
  const modelActions = byId('auto-model-actions');
  const modelSave = byId('auto-model-save');
  const modelReset = byId('auto-model-reset');
  const modelStatus = byId('auto-model-status');
  const modelLocked = byId('auto-model-locked');
  const modelFields = {
    session: byId('auto-model-session'),
    sessionEffort: byId('auto-model-session-effort'),
    agent: byId('auto-model-agent'),
    agentEffort: byId('auto-model-agent-effort'),
  };
  const modelSwitch = byId('auto-model-switch');
  let modelLoad = 0, modelSaving = false, generalModels = false;
  modelSwitch.onclick = () => {
    generalModels = !generalModels;
    void requestModels();
  };

  function fillModels(fields, data) {
    for (const role of ['session', 'agent']) {
      const model = fields[role], effort = fields[role + 'Effort'];
      model.replaceChildren(...data.models.map(id => new Option(id, id)));
      model.value = data[role];
      const updateLevels = preferred => {
        const levels = data.levels[model.value];
        effort.replaceChildren(...levels.map(level => new Option(level, level)));
        effort.value = levels.includes(preferred) ? preferred : levels.includes('medium') ? 'medium' : levels[0];
      };
      updateLevels(data[role + 'Effort']);
      model.onchange = () => updateLevels(effort.value);
    }
  }

  let saveTourModels;
  async function tourModels() {
    const project = selectedProject();
    const next = byId('tik-next');
    next.disabled = true;
    const status = note('Загружаю модели…');
    status.setAttribute('role','status');
    try {
      const response = await fetch('/api/auto-models?' + new URLSearchParams({project}));
      if (!response.ok) throw Error('Не удалось загрузить модели.');
      const data = await response.json();
      if (!status.isConnected) return;
      const grid = modelForm.querySelector('.auto-model-grid').cloneNode(true);
      const fields = {};
      for (const [key, original] of Object.entries(modelFields)) {
        const select = grid.querySelector('#' + original.id);
        select.id = 'tik-' + original.id;
        fields[key] = select;
      }
      fillModels(fields, data);
      status.textContent = data.projectProfile
        ? 'Профиль проекта «' + project + '». Другие проекты не изменятся.'
        : 'Общие настройки для всех проектов без своего профиля.';
      extra.append(grid);
      note('Настройки действуют при запуске и восстановлении сессии даже без Auto. Выбор для сабагентов передаётся как инструкция. Правила проекта имеют приоритет.');
      const changed = () => Object.keys(fields).some(key => fields[key].value !== data[key]);
      grid.onchange = () => { next.textContent = changed() ? 'Сохранить и дальше →' : 'Дальше →'; };
      saveTourModels = async () => {
        if (!changed()) return;
        if (project !== selectedProject()) throw Error('Проект изменился. Вернись на шаг назад и выбери его заново.');
        const values = Object.fromEntries(Object.entries(fields).map(([k,v]) => [k,v.value]));
        for (const field of Object.values(fields)) field.disabled = true;
        try {
          const res = await fetch('/api/auto-models', {
            method:'POST', headers:{'Content-Type':'application/json'},
            body:JSON.stringify({project, ...values}),
          });
          const result = await res.json();
          if (!res.ok) throw Error(result.error || 'Не удалось сохранить модели.');
          Object.assign(data, result);
          grid.onchange();
        } finally {
          for (const field of Object.values(fields)) field.disabled = false;
        }
      };
    } catch (err) {
      if (!status.isConnected) return;
      status.textContent = 'Модели не загрузились. Можно продолжить и настроить их позже через Auto.';
      const retry = document.createElement('button');
      retry.type = 'button';
      retry.textContent = 'Повторить загрузку';
      retry.onclick = () => show(MODELS);
      extra.append(retry);
    } finally {
      if (status.isConnected) next.disabled = false;
    }
  }

  function disableModelControls(disabled) {
    modelSwitch.disabled = modelSaving;
    for (const select of Object.values(modelFields)) select.disabled = disabled;
    modelSave.disabled = modelReset.disabled = disabled;
  }

  async function requestModels(change) {
    const project = profileProject;
    if (change && (modelSaving || modelForm.hidden || modelActions.hidden || project !== selectedProject())) return;
    const loadId = ++modelLoad;
    const saving = change !== undefined;
    if (saving) modelSaving = true;
    else {
      modelForm.hidden = true;
      modelLocked.hidden = true;
    }
    disableModelControls(true);
    modelStatus.textContent = saving ? 'Сохраняю модели…' : 'Загружаю модели…';
    try {
      const response = saving
        ? await fetch('/api/auto-models', {
          method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({project: generalModels ? '' : project, ...change}),
        })
        : await fetch('/api/auto-models?' + new URLSearchParams({project: generalModels ? '' : project}));
      const data = await response.json();
      if (!response.ok) throw Error(data.error || 'Не удалось загрузить или сохранить модели.');
      if (loadId !== modelLoad) return;
      fillModels(modelFields, data);
      modelSwitch.hidden = !generalModels && !data.projectProfile;
      modelSwitch.textContent = generalModels ? 'К настройкам проекта' : 'Изменить общие настройки';
      modelLocked.hidden = false;
      modelLocked.textContent = data.projectProfile
        ? 'Настройки только для ' + project + '. Сброс вернёт исходные параметры проекта.'
        : 'Общие настройки действуют для проектов без своего профиля.';
      modelForm.hidden = false;
      modelStatus.textContent = saving ? 'Настройки сохранены.' : '';
      if (change?.reset) modelStatus.textContent = 'Настройки по умолчанию восстановлены.';
    } catch (error) {
      if (loadId === modelLoad) modelStatus.textContent = error.message || 'Не удалось загрузить или сохранить модели.';
    } finally {
      if (saving) modelSaving = false;
      if (loadId === modelLoad) disableModelControls(modelForm.hidden || modelActions.hidden);
    }
  }

  modelForm.onsubmit = event => {
    event.preventDefault();
    return requestModels(Object.fromEntries(Object.entries(modelFields).map(([field, select]) => [field, select.value])));
  };
  modelReset.onclick = () => requestModels({reset: true});

  const autoDefault = byId('auto-help-default');
  const autoStatus = byId('auto-help-status');
  let autoSaving = false, autoHelpLoad = 0;
  window.openAutoHelp = async () => {
    if (autoHelp.open || dialog.open || autoSaving || profileBusy || modelSaving) return;
    const loadId = ++autoHelpLoad;
    const fromTour = !tour.hidden;
    byId('auto-help-settings').hidden = fromTour;
    autoDefault.disabled = true;
    autoStatus.textContent = fromTour ? '' : 'Загружаю настройку…';
    profileSetup.hidden = true;
    profileProject = selectedProject();
    profileData = null;
    byId('auto-profile-project').textContent = profileProject || 'Выбери проект в верхней панели, чтобы настроить его скиллы.';
    byId('auto-profile-controls').hidden = !profileProject;
    byId('auto-profile-setup-status').textContent = '';
    byId('auto-profile-updated').hidden = true;
    autoHelp.showModal();
    byId('auto-help-title').focus();
    generalModels = false;
    modelSwitch.hidden = true;
    void requestModels();
    void requestProfile();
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
  const startedSkills = new Set();
  function skillControls(autoStart = false) {
    const name = selectedProject();
    if (!name) {
      note('Выбери один проект вверху. Можно вернуться к настройке позже через Тика.');
      return;
    }
    byId('tik-title').textContent = 'Скиллы для «' + name + '»';
    const launch = document.createElement('button');
    launch.type = 'button';
    launch.id = 'tik-skills-launch';
    launch.className = 'primary';
    launch.textContent = 'Адаптировать скиллы под проект';
    const compare = document.createElement('button');
    compare.type = 'button';
    compare.className = 'link';
    compare.id = 'tik-skills-compare';
    compare.textContent = 'Проверить черновик и версии';
    extra.append(launch, compare);
    launch.hidden = compare.hidden = true;
    const status = note('Проверяю скиллы проекта…');
    status.setAttribute('role', 'status');
    const visible = () => launch.isConnected && !tour.hidden && index === SKILLS && name === selectedProject();
    let timer;
    async function startDraft() {
      if (!visible() || setupBusy) return;
      clearTimeout(timer);
      startedSkills.add(name);
      launch.hidden = true;
      const ok = await launchSetup('automation', status);
      if (!visible()) return;
      launch.hidden = false;
      if (!ok) {
        startedSkills.delete(name);
        launch.textContent = 'Повторить запуск';
        return;
      }
      launch.textContent = 'Открыть сессию Codex';
      status.textContent = 'Codex готовит черновик. Можешь продолжить знакомство и вернуться в Auto позже.';
      timer = setTimeout(() => check(false, 100), 3000);
    }
    async function check(begin, polls = 0) {
      if (!visible()) return;
      try {
        const data = await window.taskbotAutoProfileRequest(name);
        if (!visible()) return;
        compare.hidden = false;
        if (protectedProfile(data)) {
          launch.hidden = true;
          compare.textContent = 'Посмотреть источники';
          status.textContent = 'Все пять скиллов уже есть в проекте или назначены тобой. Ничего создавать не нужно.';
        } else if (data.draft) {
          startedSkills.add(name);
          launch.hidden = true;
          compare.className = 'primary';
          compare.textContent = 'Сравнить и сохранить скиллы';
          status.textContent = 'Черновик готов. ' + (skillUpdate(data) || 'Изменения ещё не применены.');
        } else if (polls && !data.warning) {
          timer = setTimeout(() => check(false, polls - 1), 3000);
        } else if (begin && !startedSkills.has(name) && !data.warning && !setupBusy) {
          await startDraft();
        } else {
          launch.hidden = false;
          launch.textContent = data.updatedAt ? 'Обновить скиллы проекта' : 'Адаптировать скиллы под проект';
          status.textContent = data.warning || skillUpdate(data) || 'Черновика пока нет. Проверить его можно и позже в Auto.';
        }
      } catch (error) {
        if (visible()) status.textContent = error.message || 'Не удалось проверить скиллы. Повтори настройку через Auto.';
      }
      if (visible()) layout();
    }
    launch.onclick = () => void startDraft();
    compare.onclick = () => void window.openAutoHelp();
    void check(autoStart);
    syncSetup();
  }
  autoHelp.addEventListener('close', () => {
    if (!tour.hidden && index === SKILLS) show(SKILLS);
  });
  byId('project').addEventListener('change', () => {
    if (!tour.hidden && index === SKILLS) show(SKILLS);
    const field = byId('tik-path');
    if (field) {
      field.title = field.value = byId('project').dataset.path || '';
      requestAnimationFrame(revealFolder);
    }
  });
  const workModes = {project:'По правилам проекта', plan:'Сначала согласовать план', execute:'Выполнить и проверить'};
  async function setupSummary() {
    const chatProject = byId('chat-project').textContent.replace(/^Проект:\s*/, '').trim();
    const project = selectedProject() || (chatProject === '—' ? '' : chatProject);
    const summary = document.createElement('dl');
    summary.id = 'tik-summary';
    extra.append(summary);
    function row(label, value) {
      const key = document.createElement('dt'), result = document.createElement('dd');
      key.textContent = label;
      result.textContent = value;
      summary.append(key, result);
    }
    row('Проект чата', project || '—');
    row('Терминал', nameOfTerminal());
    row('Режим', workModes[profile.autonomy]);
    row('Auto для новых задач', profile.auto_default !== false ? 'Включён' : 'Выключен');
    try {
      const response = await fetch('/api/auto-models?' + new URLSearchParams({project}));
      if (!response.ok) throw Error();
      const data = await response.json();
      row('Сессия', data.session + ' · ' + data.sessionEffort);
      row('Сабагенты', data.agent + ' · ' + data.agentEffort);
    } catch {
      row('Модели', 'Проверь в Auto');
    }
  }
  function show(step, autoStart = false) {
    index = step;
    const [id, title, copy, next] = steps[index];
    endHints();
    tour.hidden = false;
    byId('tik-error').hidden = true;
    const position = order.indexOf(index);
    byId('tik-count').textContent = skillsOnly ? 'Скиллы проекта' : (position+1)+' из '+order.length;
    byId('tik-dots').hidden = skillsOnly;
    byId('tik-dots').replaceChildren(...order.map((_, i) => {
      const dot = document.createElement('i');
      dot.className = i === position ? 'here' : i < position ? 'past' : '';
      return dot;
    }));
    byId('tik-title').textContent = title;
    byId('tik-copy').textContent = copy;
    byId('tik-back').hidden = skillsOnly || position === 0;
    byId('tik-skip').hidden = skillsOnly || index === SKILLS || index === 8;
    byId('tik-next').textContent = skillsOnly ? 'Закрыть' : next || 'Дальше →';
    extra.replaceChildren();
    saveTourModels = null;
    byId('tik-next').disabled = false;
    sample.hidden = index !== 6 && index !== ARTIFACT;
    if (!sample.hidden) showLesson(index === ARTIFACT);
    if (index === MODELS) void tourModels();
    notice.open = index === 4 || openBefore;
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
      for (const [key, label] of Object.entries(workModes)) {
        mode.add(new Option(label, key));
      }
      mode.value = profile.autonomy;
      const modeBox = document.createElement('div');
      modeBox.className = 'tik-work-mode';
      modeBox.append(mode);
      extra.append(modeBox);
      const autoOption = document.createElement('label');
      autoOption.className = 'auto-option';
      autoOption.innerHTML = '<input type="checkbox" id="tik-auto-default"><span>Включать Auto для новых задач <small class="muted">(рекомендуется)</small></span>';
      extra.append(autoOption);
      byId('tik-auto-default').checked = profile.auto_default !== false;
      const autoWhy = document.createElement('button');
      autoWhy.type = 'button';
      autoWhy.className = 'link auto-why';
      autoWhy.textContent = 'Как работает Auto';
      autoWhy.onclick = () => void window.openAutoHelp();
      extra.append(autoWhy);
      if (selectedProject()) note('На следующем шаге Codex начнёт адаптацию скиллов TaskBot. Сохранить их можно после проверки.');
    }
    if (index === SKILLS) skillControls(autoStart);
    if (index === 4) {
      note('Настройки каналов сохраняются сразу.');
      telegramGuide();
    }
    if (index === 5) {
      const field = document.createElement('textarea');
      field.id = 'tik-demo-task';
      field.setAttribute('aria-label','Текст учебной задачи');
      field.value = demo || byId('chat-example-text').textContent;
      extra.append(field);
      note('Пример можно открыть снова. Нажми «Пример, как ставить задачи» справа от заголовка TaskBot AI.');
      note('Снимок экрана можно вставить в рабочий чат через ⌘V.');
    }
    if (index === 6) {
      byId('tik-copy').textContent = 'В реальной задаче кнопка «Агент» откроет Codex в '+nameOfTerminal()+
        ' с описанием и вложениями. Нажми на учебную кнопку, чтобы увидеть пример без запуска.';
    }
    if (index === 8) void setupSummary();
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
    if (skillsOnly) {
      tour.hidden = true;
      tour.classList.remove('moving');
      skillsOnly = busy = false;
      start.focus({preventScroll:true});
      return;
    }
    const patch = {status, step};
    if (status === 'active' && index === 3) {
      patch.autonomy = extra.querySelector('select').value;
      patch.auto_default = byId('tik-auto-default').checked;
    }
    if (index === 5) demo = byId('tik-demo-task').value.trim();
    try {
      if (index === MODELS && status === 'active' && step === 3) {
        if (byId('tik-next').disabled) return;
        await saveTourModels?.();
      }
      if (index === 1 && step === 2 && status === 'active') {
        const path = byId('tik-path').value.trim();
        if (path && path !== byId('project').dataset.path) {
          openFolder(path);
          return;
        }
      }
      profile = await api(patch);
      if (status === 'active') return show(step, index === 3 && step === SKILLS);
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
      skillsOnly = manual === 'skills';
      if (!skillsOnly) localTour(true);
      initialY = scrollY;
      openBefore = notice.open;
      demo = '';
      show(skillsOnly ? SKILLS : manual === 'folder' ? 1 : manual === 'iterm' ? 2 : manual === 'telegram' ? 4 : profile.status === 'active' && order.includes(profile.step) ? profile.step : order[0]);
    } catch (err) {
      if (manual) window.alert('Тик не смог загрузить настройки. Проверь подключение к TaskBot.');
    } finally { busy = false; }
  }
  function ready() {
    if (!autoChecked && !start.disabled && !document.hidden) {
      autoChecked = true;
      const url = new URL(location.href);
      const mode = url.searchParams.get('tour');
      const manual = ['folder','telegram','iterm','skills'].includes(mode) ? mode : mode === '1';
      if (manual) {
        url.searchParams.delete('tour');
        history.replaceState(history.state,'',url);
      }
      void begin(manual);
    } else layout();
  }
  const hints = {
    'h-bot': ['Состояние Telegram-бота','Показывает, запущен ли Telegram-бот TaskBot. Он принимает сообщения и проверяет условия пингов.'],
    'open-window-btn': ['Отдельное окно','Открывает панель TaskBot в собственном окне, чтобы держать задачи рядом с терминалом.'],
    'auto-help-btn': ['Настройки Auto','Здесь выбирают модели и уровень мышления, проверяют скиллы проекта и настраивают Auto для новых задач.'],
    'theme-btn': ['Оформление','Меняет тему, цвет акцента, плотность карточек и размер текста.'],
    'project-box': ['Проект','Выбирает задачи проекта и рабочую папку для новых сессий Codex.'],
    'agent-terminal-box': ['Где запускать агента','Выбери Orca или iTerm2 для кнопки «Агент». Уже открытые сессии останутся на месте.'],
    'hub-btn': ['Оркестратор','Открывает сессию, которая координирует работу над выбранным проектом.'],
    'adopt-btn': ['Открытые сессии','Показывает, какие сессии Codex можно добавить в TaskBot. Сначала можно проверить список.'],
    'chat-input': ['TaskBot AI','Здесь удобно ставить задачи. Опиши, что уже готово и что осталось сделать. Добавь ссылку на PR или вставь скриншот через ⌘V.'],
    'chat-example': ['Пример, как ставить задачи','Показывает, как передать агенту контекст ревью, ссылку на задачу и критерий проверки. Твой черновик останется в поле ввода.'],
    'chat-send': ['Отправить запрос','Передаёт текст и вложения TaskBot AI. В поле ввода можно нажать Enter.'],
    'chat-history': ['История','Раскрывает прошлые запросы к TaskBot AI и ответы на них.'],
    'bot-toggle': ['Управление Telegram-ботом','Запускает или останавливает бота. Пока он выключен, новые команды из Telegram не обрабатываются.'],
    'bot-restart': ['Перезапуск Telegram-бота','Останавливает и снова запускает бота. Пригодится, если он перестал отвечать.'],
    'notifications-test': ['Тестовый баннер','Показывает пробное уведомление macOS, чтобы проверить разрешения.'],
    'notifications-read-all': ['Прочитать все','Отмечает все текущие уведомления прочитанными.'],
    'links-edit-btn': ['Быстрые ссылки','Здесь можно закрепить адреса, которые нужны под рукой, изменить подписи или убрать ссылки.'],
    'pings': ['Активные пинги','Здесь видны события, о которых ты попросил напомнить. Пинг удобнее поставить в чате агента. Можно и через TaskBot AI.'],
    'prs': ['Открытые PR','Показывает открытые запросы на слияние по задачам. По ссылке можно перейти к обсуждению кода.'],
    'notifications-panel': ['Уведомления','Здесь появляются сообщения бота. В разделе «Каналы» можно выбрать, куда их получать.'],
    'quick-links-card': ['Быстрые ссылки','Открывают закреплённые адреса. Изменить список можно кнопкой «Изменить».'],
    'chat-panel': ['TaskBot AI','Здесь можно ставить задачи, просить о напоминаниях и закреплять ссылки.'],
  };
  const hintRules = [
    ['#pings button','Отменить пинг','Бот перестанет ждать это событие и не отправит напоминание.'],
    ['#pings a','Условие пинга','Открывает страницу, на которой можно проверить ожидаемое событие.'],
    ['#prs a','Открыть PR','Показывает на GitHub изменения кода, комментарии и результаты проверок.'],
    ['#quick-links a','Закреплённая ссылка','Открывает сохранённый адрес. Список можно изменить в блоке быстрых ссылок.'],
    ['#notifications-panel summary','Каналы','Раскрывает настройки баннеров macOS и уведомлений Telegram.'],
    ['.brand','Главная','Возвращает к начальной странице TaskBot.'],
    ['.search','Поиск','Ищет задачи по тексту. Для быстрого перехода к поиску нажми клавишу «/».'],
    ['[data-tab="open"]','Открытые','Оставляет в списке задачи, которые ещё в работе.'],
    ['[data-tab="closed"]','Закрытые','Здесь можно найти сделанные и убранные задачи и вернуть их в работу.'],
    ['[data-tab="all"]','Все задачи','Показывает открытые и закрытые задачи вместе. Фильтр проекта сохраняется.'],
    ['.task-title','Изменить задачу','Нажми на название, чтобы исправить описание, срок или проект. Затем сохрани изменения.'],
    ['.agent.on','Вернуться к агенту','Переключает на уже открытую сессию этой задачи. Заново запускать её не нужно.'],
    ['.agent','Запустить агента','Открывает Codex с описанием задачи или продолжает её предыдущую сессию в выбранном терминале.'],
    ['.task-auto','Auto для задачи','При запуске или восстановлении Codex добавляет рабочие инструкции и скиллы. Открытая сессия продолжит работу как раньше.'],
    ['.closed .doneb','Вернуть','Снова делает задачу открытой. Она появится во вкладке «Открытые».'],
    ['.doneb','Сделал','После подтверждения переносит задачу в закрытые с отметкой о выполнении.'],
    ['.secs button','Убрать задачу','Переносит задачу в закрытые без отметки о выполнении. Там её можно вернуть.'],
    ['.more','Описание','Разворачивает или сворачивает длинное описание задачи.'],
    ['.artifact-create','Подготовить артефакт','Отправляет запрос в открытый чат задачи. Агент учтёт обсуждение и результаты проверок, а ссылка появится в карточке.'],
    ['.artifact-chip','Открыть артефакт','Открывает прикреплённый к задаче материал.'],
    ['.task a.chip.line','Связанный PR','Открывает изменения кода и их обсуждение. Цвет точки показывает состояние PR.'],
    ['.task a.chip','Карточка задачи','Открывает связанную задачу во внешнем трекере.'],
    ['.task .details a','Ссылка из описания','Открывает адрес, который добавили в описание задачи.'],
    ['.task .tree','Рабочая копия','Папка, в которой агент работает над этой задачей.'],
    ['.task .details','Описание задачи','Здесь находятся условия и детали для агента. Чтобы их изменить, нажми на название задачи.'],
    ['.task','Карточка задачи','Нажми на название для правки или на «Агент» для работы в Codex.'],
  ];
  function explain(node) {
    for (let el = node; el && el !== document.body; el = el.parentElement) {
      if (Object.hasOwn(hints, el.id)) return [el, ...hints[el.id]];
      const rule = hintRules.find(([selector]) => el.matches(selector));
      if (rule) return [el, rule[1], rule[2]];
      if (el.matches('button,a,input,textarea,select,summary') && el.title && !el.closest('.search,.sel')) {
        return [el, el.getAttribute('aria-label') || el.textContent.trim() || 'Действие', el.title];
      }
    }
  }

  const guide = document.createElement('div');
  guide.id = 'tik-hints';
  guide.hidden = true;
  guide.innerHTML = `
    <div class="tik-light"></div>
    <div class="tik-place">
      <img class="tik-bird" src="/onboarding/tik.png" alt="">
      <section class="tik-card">
        <div class="tik-inner">
          <div class="hint-label">Тик · Режим подсказок</div>
          <div role="status" aria-atomic="true"><h2></h2><p></p></div>
          <small>Для выхода нажми Esc или Тика вверху</small>
        </div>
      </section>
    </div>`;
  document.body.append(guide);
  const bubble = guide.querySelector('.tik-place'), spotlight = guide.querySelector('.tik-light');
  let highlighted, lastNode, pointer;
  function describe(node) {
    if (node && node === lastNode) return;
    lastNode = node;
    const hint = explain(node);
    // Keep the previous explanation visible while crossing gaps between controls.
    if (!hint && node && highlighted?.isConnected) return;
    const [target, title, copy] = hint || [start, 'Наведи на элемент', 'Я объясню, как он работает. Пока подсказки включены, нажатия ничего не запускают.'];
    if (target === highlighted) return;
    highlighted = target;
    bubble.querySelector('h2').textContent = title;
    bubble.querySelector('p').textContent = copy;
    positionTik(target, bubble, spotlight);
  }
  function alignHint() {
    if (guide.hidden) return;
    if (pointer) inspectAt(pointer);
    const rect = highlighted?.getBoundingClientRect();
    if (!highlighted?.isConnected || !rect.width || rect.bottom <= 0 || rect.top >= innerHeight) describe(null);
    positionTik(highlighted, bubble, spotlight);
  }
  const hintObserver = new ResizeObserver(alignHint);
  const taskObserver = new MutationObserver(() => {
    if (!highlighted?.isConnected) alignHint();
  });
  function endHints() {
    if (guide.hidden) return;
    guide.hidden = true;
    guide.classList.remove('moving');
    hintObserver.disconnect();
    taskObserver.disconnect();
    pointer = null;
    lastNode = highlighted = undefined;
    start.removeAttribute('aria-pressed');
    start.focus({preventScroll:true});
  }
  function beginHints() {
    if (!tour.hidden || document.querySelector('dialog[open]')) return;
    guide.hidden = false;
    start.setAttribute('aria-pressed','true');
    start.focus({preventScroll:true});
    describe(null);
    hintObserver.observe(bubble);
    taskObserver.observe(byId('layout'), {childList:true, subtree:true});
    requestAnimationFrame(() => { if (!guide.hidden) guide.classList.add('moving'); });
  }
  function inspectAt(event) {
    pointer = {clientX:event.clientX, clientY:event.clientY};
    const node = document.elementsFromPoint(event.clientX,event.clientY).find(el => !guide.contains(el));
    if (node && start.contains(node)) {
      if (event.type === 'click') endHints();
      return;
    }
    describe(node);
  }
  guide.onpointermove = inspectAt;
  guide.onclick = inspectAt;
  window.addEventListener('keydown', event => {
    if (guide.hidden) return;
    if (event.target === start && ['Enter',' '].includes(event.key)) {
      event.preventDefault();
      event.stopImmediatePropagation();
      endHints();
      return;
    }
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopImmediatePropagation();
      endHints();
    } else if (!event.metaKey && !event.ctrlKey && !event.altKey &&
        !['Tab','PageDown','PageUp','ArrowUp','ArrowDown','Home','End'].includes(event.key)) {
      event.preventDefault();
      event.stopImmediatePropagation();
    }
  }, true);
  window.addEventListener('focusin', event => {
    if (!guide.hidden && event.target !== start) { pointer = null; describe(event.target); }
  });
  window.addEventListener('scroll', alignHint, true);
  window.addEventListener('resize', alignHint);

  const menu = document.createElement('div');
  menu.id = 'tik-menu';
  menu.hidden = true;
  menu.innerHTML = '<button type="button" id="tik-repeat-skills">Скиллы проекта</button><button type="button" id="tik-repeat-tour">Знакомство с TaskBot</button><button type="button" id="tik-inspect">Режим подсказок</button>';
  document.body.append(menu);
  start.title = 'Тик · Скиллы проекта, знакомство и подсказки';
  start.setAttribute('aria-label', start.title);
  start.setAttribute('aria-controls', menu.id);
  start.setAttribute('aria-expanded', 'false');
  function closeMenu() {
    menu.hidden = true;
    start.setAttribute('aria-expanded', 'false');
  }
  start.onclick = () => {
    if (!menu.hidden) return closeMenu();
    menu.hidden = false;
    const rect = start.getBoundingClientRect();
    menu.style.left = clamp(rect.right - menu.offsetWidth, 8, innerWidth - menu.offsetWidth - 8) + 'px';
    menu.style.top = (rect.bottom + 6) + 'px';
    start.setAttribute('aria-expanded', 'true');
    menu.firstElementChild.focus({preventScroll:true});
  };
  menu.onclick = event => {
    if (!event.target.matches('button')) return;
    closeMenu();
    if (event.target.id === 'tik-inspect') return beginHints();
    void begin(event.target.id === 'tik-repeat-skills' ? 'skills' : true);
  };
  document.addEventListener('pointerdown', event => {
    if (!menu.hidden && !menu.contains(event.target) && !start.contains(event.target)) closeMenu();
  });
  menu.onkeydown = event => {
    if (event.key === 'Escape') {
      event.stopPropagation();
      closeMenu();
      start.focus({preventScroll:true});
    }
  };
  menu.onfocusout = event => {
    if (event.relatedTarget && !menu.contains(event.relatedTarget) && event.relatedTarget !== start) closeMenu();
  };
  window.addEventListener('resize', closeMenu);
  byId('tik-skip').onclick = () => go(index,'skipped');
  byId('tik-back').onclick = () => go(order[order.indexOf(index)-1]);
  byId('tik-next').onclick = () => index === 8 ? go(index,'done') : go(order[order.indexOf(index)+1]);
  lessonAgent.onclick = () => {
    if (index !== 6) return;
    lessonAgent.classList.add('on');
    byId('tik-title').textContent = 'Вот как стартует агент';
    byId('tik-copy').textContent = 'Codex сначала изучит проект и описание задачи. В реальной сессии он покажет первые результаты прямо в терминале.';
    layout();
  };
  const allowed = node => {
    if (autoHelp.open) return autoHelp.contains(node);
    if (dialog.open) return dialog.contains(node);
    return place.contains(node) || ([6,ARTIFACT].includes(index) && sample.contains(node)) ||
      ([1,2,4,5,SKILLS].includes(index) && anchor.contains(node) && !node.closest('#notifications-test,#notifications-list,#notifications-read-all'));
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
      const controls = [...document.querySelectorAll('button,input,textarea,select,summary,a[href]')]
        .filter(n => allowed(n) && !n.disabled && n.getClientRects().length);
      const pos = controls.indexOf(document.activeElement);
      e.preventDefault();
      controls[(pos + (e.shiftKey ? -1 : 1) + controls.length) % controls.length]?.focus({preventScroll:true});
    } else if (e.key === 'Enter' && (e.target.matches('#tik-extra input,#tik-title'))) {
      e.preventDefault(); byId('tik-next').click();
    } else if ((!allowed(e.target) && !e.metaKey && !e.ctrlKey && !e.altKey) || (e.key==='/' && !e.target.matches('input,textarea'))) {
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
