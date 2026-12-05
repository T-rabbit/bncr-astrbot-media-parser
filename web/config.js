(() => {
  'use strict';

  const PLUGIN_PATH = '/astrbot/astrbot_plugin_media_parser';
  const API_URL = `${PLUGIN_PATH}/api/config`;
  const VIDEO_MODES = [
    'url_and_link', 'url_only', 'server_and_link', 'server_only',
    'upload_and_link', 'link_only', 'markdown_links', 'cover_copy_links'
  ];
  const SETTINGS_KEYS = ['enabled', 'platforms', 'self_id', 'video_mode', 'image_mode', 'public_base_url'];

  const state = {
    accessCode: '',
    lanBypass: false,
    schema: null,
    values: {},
    baselineValues: {},
    settings: {},
    baselineSettings: {},
    runtime: null,
    revision: '',
    configuredSecrets: new Set(),
    forced: new Map(),
    definitions: new Map(),
    busy: false,
    search: '',
    filter: 'all',
    activeSection: '',
    observer: null
  };

  const byId = id => document.getElementById(id);
  const landingPage = byId('landingPage');
  const configPage = byId('configPage');
  const authPanel = byId('authPanel');
  const authForm = byId('authForm');
  const accessCodeInput = byId('accessCode');
  const unlockButton = byId('unlockButton');
  const lockButton = byId('lockButton');
  const runtimeBadge = byId('runtimeBadge');
  const workspace = byId('workspace');
  const searchInput = byId('searchInput');
  const searchCount = byId('searchCount');
  const filterBar = byId('filterBar');
  const dirtyFilterCount = byId('dirtyFilterCount');
  const secretFilterCount = byId('secretFilterCount');
  const discardButton = byId('discardButton');
  const refreshButton = byId('refreshButton');
  const saveButton = byId('saveButton');
  const sectionNav = byId('sectionNav');
  const configSections = byId('configSections');
  const emptySearchState = byId('emptySearchState');
  const clearFilterButton = byId('clearFilterButton');
  const messageBanner = byId('messageBanner');
  const savedState = byId('savedState');
  const dirtyState = byId('dirtyState');

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function clone(value) {
    return value === undefined ? undefined : JSON.parse(JSON.stringify(value));
  }

  function getPath(object, path) {
    return path.split('.').reduce((value, key) => (
      value && Object.prototype.hasOwnProperty.call(value, key) ? value[key] : undefined
    ), object);
  }

  function setPath(object, path, value) {
    const parts = path.split('.');
    let parent = object;
    for (const part of parts.slice(0, -1)) {
      if (!parent[part] || typeof parent[part] !== 'object' || Array.isArray(parent[part])) {
        parent[part] = {};
      }
      parent = parent[part];
    }
    parent[parts[parts.length - 1]] = value;
  }

  function sameValue(left, right) {
    if (Number.isNaN(left) && Number.isNaN(right)) return true;
    try { return JSON.stringify(left) === JSON.stringify(right); }
    catch (_) { return left === right; }
  }

  function showMessage(message, kind = '') {
    messageBanner.textContent = message;
    messageBanner.className = `message-banner${kind ? ` ${kind}` : ''}`;
    messageBanner.hidden = !message;
  }

  async function apiRequest(method, body) {
    const headers = { Accept: 'application/json' };
    if (state.accessCode) headers.Authorization = `Bearer ${state.accessCode}`;
    const options = { method, headers, cache: 'no-store' };
    if (body !== undefined) {
      headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify(body);
    }
    let response;
    try { response = await fetch(API_URL, options); }
    catch (_) { throw new Error('无法连接配置服务，请检查 BNCR 服务状态后重试。'); }
    let payload;
    try { payload = await response.json(); }
    catch (_) { payload = {}; }
    if (!response.ok) {
      const failure = new Error(typeof payload.error === 'string' ? payload.error : `请求失败（HTTP ${response.status}）。`);
      failure.status = response.status;
      throw failure;
    }
    return payload;
  }

  function isFieldDirty(path) {
    const definition = state.definitions.get(path);
    if (!definition || definition.type === 'object' || state.forced.has(path) || definition.invisible) return false;
    const clearBox = workspace.querySelector(`[data-clear-secret-path="${CSS.escape(path)}"]`);
    if (clearBox && clearBox.checked) return true;
    const value = getPath(state.values, path);
    const baseline = getPath(state.baselineValues, path);
    if (definition.secret && value === '') return false;
    return !sameValue(value, baseline);
  }

  function countDirtyItems() {
    if (!state.schema) return 0;
    let count = 0;
    for (const [path] of state.definitions) {
      if (isFieldDirty(path)) count += 1;
    }
    for (const key of SETTINGS_KEYS) {
      if (!sameValue(state.settings[key], state.baselineSettings[key])) count += 1;
    }
    return count;
  }

  function isDirty() {
    return countDirtyItems() > 0;
  }

  function markBusy(busy) {
    state.busy = busy;
    unlockButton.disabled = busy;
    refreshButton.disabled = busy;
    updateDirtyState();
  }

  function updateStatusDashboard(dirtyCount) {
    const statEnabled = byId('statEnabled');
    const statPlatforms = byId('statPlatforms');
    const statReload = byId('statReload');
    const statVersion = byId('statVersion');
    const statTools = byId('statTools');
    const statChanges = byId('statChanges');
    const statSecrets = byId('statSecrets');
    const publicHintBadge = byId('publicUrlHintBadge');

    const enabled = state.settings.enabled === true;
    if (statEnabled) {
      statEnabled.textContent = enabled ? '已开启解析' : '已暂停解析';
      statEnabled.className = `stat-value ${enabled ? 'ok' : 'warn'}`;
    }
    if (statPlatforms) {
      const list = Array.isArray(state.settings.platforms) && state.settings.platforms.length
        ? state.settings.platforms.join(' / ')
        : '未选择平台';
      statPlatforms.textContent = `允许平台：${list}`;
    }

    const rt = state.runtime || {};
    const canReload = rt.pluginSettingsApply === 'next_message';
    if (statReload) {
      statReload.textContent = canReload ? '下一条消息热重载' : '参数保存后需重启';
      statReload.className = `stat-value ${canReload ? 'ok' : 'warn'}`;
    }
    if (statVersion) {
      const ver = rt.runtimeVersion || 1;
      const sup = rt.supportVersion ? ` · 支持包 ${rt.supportVersion}` : '';
      statVersion.textContent = `运行版本 v${ver}${sup}`;
    }
    if (runtimeBadge) {
      runtimeBadge.textContent = `运行版本 v${rt.runtimeVersion || 1}${state.lanBypass ? ' · 内网免密' : ''}`;
      runtimeBadge.hidden = !state.revision;
    }

    const hasFfmpeg = rt.ffmpeg === 'private_tools_installed';
    if (statTools) {
      statTools.textContent = hasFfmpeg ? 'ffmpeg 私有工具就绪' : '仅基础流媒体（无 ffmpeg）';
      statTools.className = `stat-value ${hasFfmpeg ? 'ok' : ''}`;
    }

    if (statChanges) {
      statChanges.textContent = dirtyCount > 0 ? `${dirtyCount} 项待保存修改` : '无未保存修改';
      statChanges.className = `stat-value ${dirtyCount > 0 ? 'warn' : 'ok'}`;
    }
    if (statSecrets) {
      statSecrets.textContent = `已配置 ${state.configuredSecrets.size} 项敏感凭据`;
    }

    if (publicHintBadge) {
      const needsPublic = ['server_and_link', 'server_only', 'markdown_links', 'cover_copy_links'].includes(state.settings.video_mode)
        || state.settings.image_mode === 'markdown_album';
      publicHintBadge.hidden = !(needsPublic && !String(state.settings.public_base_url || '').trim());
    }
  }

  function updateFieldDirtyIndicators() {
    const sectionDirtyCounts = new Map();
    let leafDirtyTotal = 0;
    let secretLeafTotal = 0;

    for (const card of configSections.querySelectorAll('.field-card')) {
      const path = card.dataset.fieldPath;
      const definition = state.definitions.get(path);
      if (!definition || definition.type === 'object') continue;
      if (definition.secret && !definition.invisible) secretLeafTotal += 1;
      const dirty = isFieldDirty(path);
      card.classList.toggle('is-dirty', dirty);
      const revertBtn = card.querySelector('.revert-btn');
      if (revertBtn) revertBtn.hidden = !dirty;
      if (dirty) {
        leafDirtyTotal += 1;
        const sec = card.closest('.section-card');
        if (sec) {
          const key = sec.dataset.sectionKey;
          sectionDirtyCounts.set(key, (sectionDirtyCounts.get(key) || 0) + 1);
        }
      }
    }

    if (dirtyFilterCount) dirtyFilterCount.textContent = String(leafDirtyTotal);
    if (secretFilterCount) secretFilterCount.textContent = String(secretLeafTotal);

    for (const navBtn of sectionNav.querySelectorAll('[data-section]')) {
      const key = navBtn.dataset.section;
      const dot = navBtn.querySelector('.nav-dirty-dot');
      if (dot) dot.hidden = !(sectionDirtyCounts.get(key) > 0);
    }
  }

  function updateDirtyState() {
    const dirtyCount = countDirtyItems();
    const dirty = dirtyCount > 0;
    dirtyState.textContent = dirty ? `有 ${dirtyCount} 项未保存修改` : '配置已保存';
    dirtyState.className = `dirty-state${dirty ? ' dirty' : ''}`;
    savedState.textContent = dirty ? `未保存 (${dirtyCount})` : state.revision ? '已保存' : '尚未加载';
    savedState.className = `state-pill${dirty ? ' dirty' : state.revision ? ' saved' : ''}`;
    saveButton.disabled = state.busy || !state.revision || !dirty;
    if (discardButton) discardButton.disabled = state.busy || !dirty;
    if (lockButton) lockButton.hidden = !state.revision || state.lanBypass;
    updateFieldDirtyIndicators();
    updateStatusDashboard(dirtyCount);
    if (state.filter === 'dirty') applyConditionsAndSearch();
  }

  function registerDefinitions(schema, prefix = '') {
    for (const [key, definition] of Object.entries(schema || {})) {
      const path = prefix ? `${prefix}.${key}` : key;
      state.definitions.set(path, definition);
      if (definition.type === 'object') registerDefinitions(definition.items || {}, path);
    }
  }

  function textInput(path, type, value, placeholder = '') {
    const input = element('input');
    input.type = type;
    input.dataset.path = path;
    input.dataset.kind = 'scalar';
    input.autocomplete = 'off';
    if (placeholder) input.placeholder = placeholder;
    input.value = value == null ? '' : String(value);
    return input;
  }

  function forcedControl(path, definition, value) {
    const display = element('div', 'forced-value');
    if (definition.type === 'bool') {
      const input = element('input');
      input.type = 'checkbox';
      input.checked = value === true;
      input.disabled = true;
      input.dataset.path = path;
      display.append(input, document.createTextNode(value === true ? ' 已启用' : ' 已关闭'));
    } else if (definition.type === 'string') {
      const input = textInput(path, 'text', value);
      input.disabled = true;
      input.setAttribute('aria-label', `${definition.description || path}（已锁定）`);
      display.append(input);
    } else {
      display.textContent = Array.isArray(value) ? JSON.stringify(value) : String(value);
    }
    return display;
  }

  function itemValueType(definition, current) {
    if (definition.items && definition.items.type) return definition.items.type;
    if (Array.isArray(current) && current.length && typeof current[0] === 'number') {
      return Number.isInteger(current[0]) ? 'int' : 'float';
    }
    return 'string';
  }

  function makeListOptions(path, definition, current) {
    const choices = element('div', 'choice-grid');
    const selected = Array.isArray(current) ? current : [];
    for (let index = 0; index < definition.options.length; index += 1) {
      const option = definition.options[index];
      const label = element('label', 'choice');
      const checkbox = element('input');
      checkbox.type = 'checkbox';
      checkbox.dataset.path = path;
      checkbox.dataset.kind = 'option';
      checkbox.dataset.optionIndex = String(index);
      checkbox.checked = selected.some(value => sameValue(value, option));
      const optionLabel = Array.isArray(definition.labels) && definition.labels[index] !== undefined
        ? definition.labels[index]
        : option;
      label.append(checkbox, element('span', '', optionLabel));
      choices.append(label);
    }
    return choices;
  }

  function revertSingleField(path) {
    const definition = state.definitions.get(path);
    if (!definition || definition.type === 'object' || state.forced.has(path)) return;
    const baseline = clone(getPath(state.baselineValues, path));
    setPath(state.values, path, definition.secret ? '' : baseline);

    const card = configSections.querySelector(`.field-card[data-field-path="${CSS.escape(path)}"]`);
    if (card) {
      const clearBox = card.querySelector('[data-clear-secret-path]');
      if (clearBox) clearBox.checked = false;
      if (definition.type === 'bool') {
        const cb = card.querySelector('input[type="checkbox"][data-kind="scalar"]');
        if (cb) {
          cb.checked = baseline === true;
          const textNode = cb.parentElement && cb.parentElement.querySelector('.bool-state-text');
          if (textNode) textNode.textContent = cb.checked ? '已启用' : '已关闭';
        }
      } else if (definition.type === 'list' && Array.isArray(definition.options)) {
        const arr = Array.isArray(baseline) ? baseline : [];
        for (const cb of card.querySelectorAll('input[data-kind="option"]')) {
          const opt = definition.options[Number(cb.dataset.optionIndex)];
          cb.checked = arr.some(v => sameValue(v, opt));
        }
      } else if (definition.type === 'list') {
        const ta = card.querySelector('textarea[data-kind="list-text"]');
        if (ta) ta.value = Array.isArray(baseline) ? baseline.join('\n') : '';
      } else {
        const scalar = card.querySelector('[data-kind="scalar"]');
        if (scalar) {
          scalar.disabled = false;
          scalar.value = definition.secret ? '' : (baseline == null ? '' : String(baseline));
        }
        const slider = card.querySelector('input[type="range"]');
        if (slider && baseline != null) slider.value = String(baseline);
      }
    }
    applyConditionsAndSearch();
    updateDirtyState();
  }

  function buildControl(path, definition, field) {
    const value = getPath(state.values, path);
    const forcedEntry = state.forced.get(path);
    const badgesBox = field.querySelector('.field-badges');

    if (forcedEntry) {
      field.classList.add('locked-card');
      badgesBox.append(element('span', 'forced-badge', `已锁定 · ${forcedEntry.reason}`));
      field.append(forcedControl(path, definition, forcedEntry.value));
      return;
    }

    if (definition.type === 'object') {
      field.classList.add('object-group');
      const children = element('div', 'field-list');
      for (const [key, childDefinition] of Object.entries(definition.items || {})) {
        children.append(buildField(key, childDefinition, path));
      }
      field.append(children);
      return;
    }

    const revertBtn = element('button', 'revert-btn', '还原');
    revertBtn.type = 'button';
    revertBtn.hidden = true;
    revertBtn.addEventListener('click', () => revertSingleField(path));
    badgesBox.append(revertBtn);

    const control = element('div', 'field-control');
    if (definition.type === 'bool') {
      const label = element('label', 'bool-control-row');
      const checkbox = element('input', 'switch-input');
      checkbox.type = 'checkbox';
      checkbox.checked = value === true;
      checkbox.dataset.path = path;
      checkbox.dataset.kind = 'scalar';
      const stateSpan = element('span', 'bool-state-text', value === true ? '已启用' : '已关闭');
      label.append(checkbox, stateSpan);
      checkbox.addEventListener('change', () => {
        stateSpan.textContent = checkbox.checked ? '已启用' : '已关闭';
      });
      control.append(label);
    } else if (definition.type === 'string' && Array.isArray(definition.options)) {
      const select = element('select');
      select.dataset.path = path;
      select.dataset.kind = 'scalar';
      definition.options.forEach((option, index) => {
        const labelText = Array.isArray(definition.labels) && definition.labels[index] !== undefined
          ? definition.labels[index]
          : option;
        const item = element('option', '', labelText);
        item.value = String(option);
        if (sameValue(option, value)) item.selected = true;
        select.append(item);
      });
      control.append(select);
    } else if (definition.type === 'string') {
      if (definition.secret) {
        const line = element('div', 'secret-line');
        const hasSaved = state.configuredSecrets.has(path);
        const input = textInput(path, 'password', '', hasSaved ? '已配置凭据，留空保留原值' : '未配置，输入后保存生效');
        input.autocomplete = 'new-password';
        input.spellcheck = false;
        const peekBtn = element('button', 'peek-btn', '显示');
        peekBtn.type = 'button';
        peekBtn.disabled = true;
        peekBtn.addEventListener('click', () => {
          const showing = input.type === 'text';
          input.type = showing ? 'password' : 'text';
          peekBtn.textContent = showing ? '显示' : '隐藏';
        });
        const statusChip = element(
          'span',
          `secret-status${hasSaved ? '' : ' empty'}`,
          hasSaved ? '已保存凭据' : '未设置'
        );
        line.append(input, peekBtn, statusChip);
        control.append(line);

        const clearLabel = element('label', 'secret-clear');
        const clear = element('input');
        clear.type = 'checkbox';
        clear.dataset.clearSecretPath = path;
        clear.addEventListener('change', () => {
          if (clear.checked) {
            input.value = '';
            input.type = 'password';
            peekBtn.textContent = '显示';
            peekBtn.disabled = true;
            setPath(state.values, path, '');
          }
          input.disabled = clear.checked;
          updateDirtyState();
        });
        input.addEventListener('input', () => {
          if (clear.checked) clear.checked = false;
          input.disabled = false;
          peekBtn.disabled = input.value.length === 0;
          if (!input.value.length) {
            input.type = 'password';
            peekBtn.textContent = '显示';
          }
        });
        clearLabel.append(clear, element('span', '', '清除已保存凭据'));
        control.append(clearLabel);
      } else {
        const input = textInput(path, 'text', value);
        if (definition._special === 'select_provider') {
          input.placeholder = '可填写 AstrBot 中已配置的提供商 ID';
        }
        control.append(input);
      }
    } else if (definition.type === 'int' || definition.type === 'float') {
      const row = element('div', 'number-row');
      const input = element('input');
      input.type = 'number';
      input.dataset.path = path;
      input.dataset.kind = 'scalar';
      const min = definition.min !== undefined ? definition.min : definition.slider && definition.slider.min;
      const max = definition.max !== undefined ? definition.max : definition.slider && definition.slider.max;
      if (min !== undefined) input.min = String(min);
      if (max !== undefined) input.max = String(max);
      input.step = definition.type === 'int'
        ? '1'
        : String(definition.slider && definition.slider.step !== undefined ? definition.slider.step : 'any');
      input.value = value === undefined || value === null ? '' : String(value);
      row.append(input);
      if (definition.slider && definition.slider.min !== undefined && definition.slider.max !== undefined) {
        const range = element('input');
        range.type = 'range';
        range.min = String(definition.slider.min);
        range.max = String(definition.slider.max);
        range.step = String(definition.slider.step !== undefined ? definition.slider.step : 1);
        range.value = String(value === undefined || value === null ? definition.slider.min : value);
        range.dataset.sliderPath = path;
        range.setAttribute('aria-label', `${definition.description || path}滑块`);
        range.addEventListener('input', () => {
          input.value = range.value;
          input.dispatchEvent(new Event('input', { bubbles: true }));
        });
        input.addEventListener('input', () => {
          if (input.value !== '') range.value = input.value;
        });
        row.append(range);
      }
      control.append(row);
    } else if (definition.type === 'list' && Array.isArray(definition.options)) {
      control.append(makeListOptions(path, definition, value));
    } else if (definition.type === 'list') {
      const textarea = element('textarea');
      textarea.dataset.path = path;
      textarea.dataset.kind = 'list-text';
      textarea.value = Array.isArray(value) ? value.join('\n') : '';
      textarea.placeholder = itemValueType(definition, value) === 'string' ? '每行填写一项' : '每行填写一个数字';
      control.append(textarea);
    } else {
      const fallback = textInput(path, 'text', value);
      fallback.readOnly = true;
      fallback.setAttribute('aria-label', `${definition.description || path}（暂不支持编辑）`);
      control.append(fallback);
    }
    field.append(control);

    if (definition.secret) {
      field.append(element('small', 'field-hint', '凭据不会从服务端回显；留空保留现有值，只有勾选清除才会删除。'));
    }
  }

  function buildField(key, definition, parentPath) {
    const path = parentPath ? `${parentPath}.${key}` : key;
    const field = element('article', 'field-card');
    field.dataset.fieldPath = path;
    field.dataset.search = `${path} ${definition.description || ''} ${definition.hint || ''}`.toLocaleLowerCase();
    field.dataset.invisible = definition.invisible === true ? 'true' : 'false';
    field.dataset.condition = definition.condition ? JSON.stringify(definition.condition) : '';
    field.dataset.parentPath = parentPath || '';
    field.dataset.type = definition.type || '';
    field.dataset.secret = definition.secret === true ? 'true' : 'false';

    const titleRow = element('div', 'field-title-row');
    const titleGroup = element('div', 'field-heading-group');
    titleGroup.append(element('span', 'field-label', definition.description || key));
    titleGroup.append(element('code', 'field-path', path));
    const badges = element('div', 'field-badges');
    titleRow.append(titleGroup, badges);
    field.append(titleRow);
    if (definition.hint) field.append(element('p', 'field-hint', definition.hint));
    buildControl(path, definition, field);
    return field;
  }

  function installScrollSpy() {
    if (state.observer) {
      state.observer.disconnect();
      state.observer = null;
    }
    if (typeof IntersectionObserver !== 'function') return;
    state.observer = new IntersectionObserver(entries => {
      if (state.search.trim()) return;
      const visible = entries
        .filter(entry => entry.isIntersecting && !entry.target.hidden)
        .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
      if (visible.length > 0) {
        activateSection(visible[0].target.dataset.sectionKey, false);
      }
    }, { rootMargin: '-12% 0px -72% 0px', threshold: 0 });

    for (const sec of configSections.querySelectorAll('.section-card')) {
      state.observer.observe(sec);
    }
  }

  function renderSchema() {
    state.definitions.clear();
    registerDefinitions(state.schema);
    sectionNav.replaceChildren();
    configSections.replaceChildren();
    const sections = Object.entries(state.schema);
    for (const [key, definition] of sections) {
      if (!definition || definition.type !== 'object') continue;
      const sectionId = `section-${key}`;
      const button = element('button', 'nav-button');
      button.type = 'button';
      button.dataset.section = key;
      const labelSpan = element('span', 'nav-label', definition.description || key);
      const metaSpan = element('span', 'nav-meta');
      const dirtyDot = element('span', 'nav-dirty-dot');
      dirtyDot.hidden = true;
      metaSpan.append(dirtyDot);
      button.append(labelSpan, metaSpan);
      button.addEventListener('click', () => activateSection(key, true));
      sectionNav.append(button);

      const section = element('section', 'section-card panel');
      section.id = sectionId;
      section.dataset.sectionKey = key;
      const header = element('header', 'section-header');
      const headingWrap = element('div');
      headingWrap.append(element('h2', '', definition.description || key));
      if (definition.hint) headingWrap.append(element('p', 'muted', definition.hint));
      header.append(headingWrap, element('span', 'section-key-tag', key));
      section.append(header);

      const fields = element('div', 'field-list');
      for (const [childKey, childDefinition] of Object.entries(definition.items || {})) {
        fields.append(buildField(childKey, childDefinition, key));
      }
      section.append(fields);
      configSections.append(section);
    }
    renderSettings();
    applyConditionsAndSearch();
    installScrollSpy();
    activateSection(sections.find(([, item]) => item && item.type === 'object')?.[0] || '', false);
  }

  function renderSettings() {
    const enabled = byId('settings-enabled');
    const selfId = byId('settings-self-id');
    const videoMode = byId('settings-video-mode');
    const imageMode = byId('settings-image-mode');
    const publicBase = byId('settings-public-base-url');
    enabled.checked = state.settings.enabled === true;
    selfId.value = state.settings.self_id || '';
    if (imageMode) imageMode.value = state.settings.image_mode === 'markdown_album' ? 'markdown_album' : 'original';
    if (publicBase) publicBase.value = state.settings.public_base_url || '';
    if (videoMode) {
      videoMode.value = VIDEO_MODES.includes(state.settings.video_mode) ? state.settings.video_mode : 'url_and_link';
    }
    for (const checkbox of workspace.querySelectorAll('[data-path="settings.platforms"]')) {
      checkbox.checked = Array.isArray(state.settings.platforms) && state.settings.platforms.includes(checkbox.value);
    }
  }

  function conditionMatches(field) {
    if (!field.dataset.condition) return true;
    let condition;
    try { condition = JSON.parse(field.dataset.condition); }
    catch (_) { return true; }
    const siblingValues = getPath(state.values, field.dataset.parentPath || '');
    return Object.entries(condition).every(([name, expected]) => sameValue(siblingValues && siblingValues[name], expected));
  }

  function matchesFilter(field) {
    if (state.filter === 'all') return true;
    if (field.dataset.type === 'object') return false;
    if (state.filter === 'dirty') return isFieldDirty(field.dataset.fieldPath);
    if (state.filter === 'secrets') return field.dataset.secret === 'true';
    return true;
  }

  function applyConditionsAndSearch() {
    const query = state.search.trim().toLocaleLowerCase();
    const filtering = Boolean(query) || state.filter !== 'all';
    const sectionHasVisibleMatch = new Map();
    let matchedLeaves = 0;

    for (const section of configSections.querySelectorAll('.section-card')) {
      const fields = Array.from(section.querySelectorAll('.field-card'));
      const visibility = new Map();
      for (const field of fields) {
        const parent = field.parentElement.closest('.field-card');
        const ownCondition = conditionMatches(field) && field.dataset.invisible !== 'true';
        const parentCondition = !parent || (conditionMatches(parent) && parent.dataset.invisible !== 'true');
        const searchMatch = !query || field.dataset.search.includes(query);
        const filterMatch = matchesFilter(field);
        const visible = ownCondition && parentCondition && searchMatch && filterMatch;
        visibility.set(field, visible);
        if (visible && field.dataset.type !== 'object') matchedLeaves += 1;
      }
      // Keep object group ancestors visible whenever a nested child matches search/filter.
      for (const field of fields.slice().reverse()) {
        const descendants = Array.from(field.querySelectorAll('.field-card'));
        if (filtering && descendants.some(child => visibility.get(child) === true) && conditionMatches(field) && field.dataset.invisible !== 'true') {
          visibility.set(field, true);
        }
      }
      for (const field of fields) field.hidden = visibility.get(field) !== true;
      const anyVisible = fields.some(field => !field.hidden);
      section.hidden = filtering && !anyVisible;
      sectionHasVisibleMatch.set(section.dataset.sectionKey, !section.hidden);
    }

    for (const button of sectionNav.querySelectorAll('[data-section]')) {
      button.hidden = filtering && !sectionHasVisibleMatch.get(button.dataset.section);
    }

    if (searchCount) {
      searchCount.hidden = !filtering;
      searchCount.textContent = `匹配 ${matchedLeaves} 项`;
    }
    if (emptySearchState) {
      emptySearchState.hidden = !filtering || matchedLeaves > 0;
    }

    if (query) {
      const exact = Array.from(configSections.querySelectorAll('.field-card')).find(
        field => field.dataset.fieldPath.toLocaleLowerCase() === query && !field.hidden
      );
      if (exact) {
        const section = exact.closest('.section-card');
        if (section) activateSection(section.dataset.sectionKey, false);
        exact.scrollIntoView({ block: 'center', behavior: 'smooth' });
      }
    }
  }

  function activateSection(key, scroll) {
    if (!key) return;
    state.activeSection = key;
    for (const button of sectionNav.querySelectorAll('[data-section]')) {
      button.classList.toggle('active', button.dataset.section === key);
    }
    if (scroll) {
      const section = byId(`section-${key}`);
      if (section) section.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  }

  function updatePathFromControl(path, control) {
    if (path === 'settings.platforms') {
      state.settings.platforms = Array.from(workspace.querySelectorAll('[data-path="settings.platforms"]:checked')).map(item => item.value);
      updateDirtyState();
      return;
    }
    if (path === 'settings.enabled') {
      state.settings.enabled = control.checked;
      updateDirtyState();
      return;
    }
    if (path === 'settings.self_id') {
      state.settings.self_id = control.value;
      updateDirtyState();
      return;
    }
    if (path === 'settings.video_mode') {
      state.settings.video_mode = VIDEO_MODES.includes(control.value) ? control.value : 'url_and_link';
      updateDirtyState();
      return;
    }
    if (path === 'settings.image_mode') {
      state.settings.image_mode = control.value === 'markdown_album' ? 'markdown_album' : 'original';
      updateDirtyState();
      return;
    }
    if (path === 'settings.public_base_url') {
      state.settings.public_base_url = control.value.trim();
      updateDirtyState();
      return;
    }
    const definition = state.definitions.get(path);
    if (!definition) return;
    if (control.dataset.kind === 'option') {
      const checked = Array.from(workspace.querySelectorAll('[data-path]')).filter(
        item => item.dataset.path === path && item.dataset.kind === 'option' && item.checked
      );
      setPath(state.values, path, checked.map(item => definition.options[Number(item.dataset.optionIndex)]));
    } else if (control.dataset.kind === 'list-text') {
      const itemType = itemValueType(definition, getPath(state.baselineValues, path));
      const entries = control.value.split(/\r?\n/).filter(line => line.length > 0);
      if (itemType === 'int') setPath(state.values, path, entries.map(value => value.trim() === '' ? NaN : Number(value)));
      else if (itemType === 'float') setPath(state.values, path, entries.map(value => value.trim() === '' ? NaN : Number(value)));
      else setPath(state.values, path, entries);
    } else if (definition.type === 'bool') {
      setPath(state.values, path, control.checked);
    } else if (definition.type === 'int' || definition.type === 'float') {
      setPath(state.values, path, control.value.trim() === '' ? NaN : Number(control.value));
    } else {
      setPath(state.values, path, control.value);
    }
    applyConditionsAndSearch();
    updateDirtyState();
  }

  function validateState() {
    for (const [path, definition] of state.definitions) {
      if (definition.type === 'object' || definition.invisible || state.forced.has(path)) continue;
      const value = getPath(state.values, path);
      if (definition.secret && value === '') continue;
      if ((definition.type === 'int' || definition.type === 'float') && value !== undefined) {
        if (typeof value !== 'number' || !Number.isFinite(value) || (definition.type === 'int' && !Number.isInteger(value))) {
          throw new Error(`${definition.description || path}必须填写有效数字。`);
        }
        const min = definition.min !== undefined ? definition.min : definition.slider && definition.slider.min;
        const max = definition.max !== undefined ? definition.max : definition.slider && definition.slider.max;
        if ((min !== undefined && value < min) || (max !== undefined && value > max)) {
          throw new Error(`${definition.description || path}超出允许范围。`);
        }
      }
      if (definition.type === 'list' && !Array.isArray(value)) throw new Error(`${definition.description || path}格式无效。`);
      if (definition.type === 'list' && !definition.options) {
        const itemType = itemValueType(definition, getPath(state.baselineValues, path));
        if (value.some(item => (itemType === 'int' ? !Number.isInteger(item) : itemType === 'float' ? !Number.isFinite(item) : typeof item !== 'string'))) {
          throw new Error(`${definition.description || path}含有无效项目，请检查每行内容。`);
        }
      }
    }
    if (!Array.isArray(state.settings.platforms) || state.settings.platforms.length === 0) {
      throw new Error('至少保留一个允许的平台；网页不能解除平台访问限制。');
    }
  }

  function makeChanges() {
    const changes = {};
    for (const [path, definition] of state.definitions) {
      if (definition.type === 'object' || definition.invisible || state.forced.has(path)) continue;
      const value = getPath(state.values, path);
      const baseline = getPath(state.baselineValues, path);
      if (definition.secret && value === '') continue;
      if (!sameValue(value, baseline)) setPath(changes, path, clone(value));
    }
    const clearSecrets = Array.from(workspace.querySelectorAll('[data-clear-secret-path]:checked')).map(input => input.dataset.clearSecretPath);
    const settings = {};
    for (const key of SETTINGS_KEYS) {
      if (!sameValue(state.settings[key], state.baselineSettings[key])) settings[key] = clone(state.settings[key]);
    }
    return { changes, clearSecrets, settings };
  }

  function hydrate(payload) {
    state.schema = payload.schema;
    state.values = clone(payload.values || {});
    state.baselineValues = clone(payload.values || {});
    state.settings = clone(payload.settings || {
      enabled: false, platforms: ['qq'], self_id: '',
      video_mode: 'url_and_link', image_mode: 'original', public_base_url: ''
    });
    state.baselineSettings = clone(state.settings);
    state.lanBypass = payload.lanBypass === true;
    state.runtime = payload.runtime || {};
    state.revision = payload.revision;
    state.configuredSecrets = new Set(Array.isArray(payload.configuredSecrets) ? payload.configuredSecrets : []);
    state.forced = new Map((Array.isArray(payload.forced) ? payload.forced : []).map(item => [item.path, item]));

    const canReload = payload.runtime && payload.runtime.pluginSettingsApply === 'next_message';
    byId('applySummary').textContent = canReload
      ? '媒体配置将在下一条链接处理前安全重载；不会中断正在处理的消息（修改自身 ID 仍需重启）。'
      : '当前机器人仍使用旧运行版本；新配置需一次受控重启读取，网页不会重启。';

    const capability = document.getElementById('tool-capability');
    if (capability) {
      capability.textContent = '文字转图使用Pillow，不依赖浏览器。浏览器自动化仅涉及仓库README截图，目前尚未适配；' + (
        payload.runtime && payload.runtime.ffmpeg === 'private_tools_installed'
          ? 'ffmpeg私有工具已安装，本地合并/转换需新版运行时接管后使用；网络取流仍由Python处理。'
          : 'ffmpeg工具尚未就绪，相关媒体转换暂不可用。'
      );
    }
    renderSchema();
    workspace.hidden = false;
    authPanel.hidden = true;
    updateDirtyState();
  }

  function discardAllChanges() {
    if (!isDirty()) return;
    if (!window.confirm('确定放弃当前页面所有未保存的修改吗？')) return;
    state.values = clone(state.baselineValues);
    state.settings = clone(state.baselineSettings);
    renderSchema();
    updateDirtyState();
    showMessage('已还原全部未保存修改。', '');
  }

  function lockWorkspace() {
    if (isDirty() && !window.confirm('当前有未保存修改，锁定页面将清空内存访问码并丢弃未保存修改。是否继续？')) return;
    state.accessCode = '';
    state.revision = '';
    workspace.hidden = true;
    authPanel.hidden = false;
    if (lockButton) lockButton.hidden = true;
    if (runtimeBadge) runtimeBadge.hidden = true;
    savedState.textContent = '已锁定';
    savedState.className = 'state-pill';
    showMessage('已清除当前页面内存中的访问码。', '');
  }

  async function loadConfig(preserveMessage = false, { silentAuthFail = false } = {}) {
    const previousMessage = preserveMessage ? messageBanner.textContent : '';
    markBusy(true);
    try {
      const payload = await apiRequest('GET');
      if (!payload || payload.plugin !== 'astrbot_plugin_media_parser' || !payload.schema || !payload.values || typeof payload.revision !== 'string') {
        throw new Error('配置服务返回的数据格式无效。');
      }
      hydrate(payload);
      showMessage(previousMessage, previousMessage ? 'success' : '');
    } catch (error) {
      if (error.status === 401 || error.status === 403) {
        state.accessCode = '';
        state.lanBypass = false;
        state.revision = '';
        workspace.hidden = true;
        authPanel.hidden = false;
        if (!silentAuthFail) showMessage(error.message || '访问码无效或无权访问，请重新输入。', 'error');
      } else if (!silentAuthFail) {
        showMessage(error.message || '读取配置失败。', 'error');
      }
    } finally {
      markBusy(false);
    }
  }

  async function unlock() {
    const entered = accessCodeInput.value.trim();
    if (!entered) { showMessage('请输入专属访问码。', 'error'); return; }
    state.accessCode = entered;
    accessCodeInput.value = '';
    await loadConfig(false);
  }

  async function saveConfig() {
    try { validateState(); }
    catch (error) { showMessage(error.message, 'error'); return; }
    const delta = makeChanges();
    if (!Object.keys(delta.changes).length && !delta.clearSecrets.length && !Object.keys(delta.settings).length) {
      updateDirtyState();
      return;
    }
    markBusy(true);
    saveButton.disabled = true;
    try {
      const result = await apiRequest('POST', {
        revision: state.revision,
        changes: delta.changes,
        clearSecrets: delta.clearSecrets,
        settings: delta.settings
      });
      if (!result || result.ok !== true || typeof result.revision !== 'string') throw new Error('保存响应格式无效。');
      const successMessage = result.message || '已保存。';
      state.revision = result.revision;
      await loadConfig(true);
      if (!messageBanner.classList.contains('error')) showMessage(successMessage, 'success');
    } catch (error) {
      if (error.status === 409) showMessage('另一窗口已修改配置，请先刷新后再保存；本次未覆盖对方修改。', 'error');
      else if (error.status === 401 || error.status === 403) {
        state.accessCode = '';
        state.revision = '';
        workspace.hidden = true;
        authPanel.hidden = false;
        showMessage(error.message || '访问码失效，请重新输入。', 'error');
      } else showMessage(error.message || '保存失败，请检查配置后重试。', 'error');
    } finally {
      markBusy(false);
    }
  }

  authForm.addEventListener('submit', event => { event.preventDefault(); unlock(); });
  saveButton.addEventListener('click', saveConfig);
  if (discardButton) discardButton.addEventListener('click', discardAllChanges);
  if (lockButton) lockButton.addEventListener('click', lockWorkspace);
  refreshButton.addEventListener('click', () => {
    if (isDirty() && !window.confirm('当前有未保存的修改，刷新配置会丢弃这些修改。是否继续？')) return;
    showMessage('', '');
    loadConfig(false);
  });
  searchInput.addEventListener('input', () => {
    state.search = searchInput.value;
    applyConditionsAndSearch();
  });
  if (filterBar) {
    filterBar.addEventListener('click', event => {
      const btn = event.target.closest('[data-filter]');
      if (!btn) return;
      state.filter = btn.dataset.filter || 'all';
      for (const chip of filterBar.querySelectorAll('[data-filter]')) {
        chip.classList.toggle('active', chip.dataset.filter === state.filter);
      }
      applyConditionsAndSearch();
    });
  }
  if (clearFilterButton) {
    clearFilterButton.addEventListener('click', () => {
      state.search = '';
      state.filter = 'all';
      searchInput.value = '';
      if (filterBar) {
        for (const chip of filterBar.querySelectorAll('[data-filter]')) {
          chip.classList.toggle('active', chip.dataset.filter === 'all');
        }
      }
      applyConditionsAndSearch();
    });
  }
  workspace.addEventListener('input', event => {
    const target = event.target;
    if (!(target instanceof HTMLInputElement || target instanceof HTMLSelectElement || target instanceof HTMLTextAreaElement)) return;
    if (target.dataset.clearSecretPath) { updateDirtyState(); return; }
    if (target.dataset.path) updatePathFromControl(target.dataset.path, target);
  });
  workspace.addEventListener('change', event => {
    const target = event.target;
    if (!(target instanceof HTMLInputElement || target instanceof HTMLSelectElement || target instanceof HTMLTextAreaElement)) return;
    if (target.dataset.clearSecretPath) { updateDirtyState(); return; }
    if (target.dataset.path) updatePathFromControl(target.dataset.path, target);
  });

  document.addEventListener('keydown', event => {
    if (workspace.hidden) return;
    if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
      event.preventDefault();
      if (!saveButton.disabled) saveConfig();
      return;
    }
    if (event.key === '/' && !(event.target instanceof HTMLInputElement || event.target instanceof HTMLTextAreaElement || event.target instanceof HTMLSelectElement)) {
      event.preventDefault();
      searchInput.focus();
      searchInput.select();
    }
  });

  window.addEventListener('beforeunload', event => {
    if (!workspace.hidden && isDirty()) {
      event.preventDefault();
      event.returnValue = '';
    }
  });

  const normalizedPath = window.location.pathname.replace(/\/+$/, '') || '/';
  if (normalizedPath === '/astrbot') {
    landingPage.hidden = false;
    configPage.hidden = true;
  } else {
    configPage.hidden = false;
    landingPage.hidden = true;
    void loadConfig(false, { silentAuthFail: true });
  }
})();
