(() => {
  'use strict';

  const PLUGIN_PATH = '/astrbot/astrbot_plugin_media_parser';
  const API_URL = `${PLUGIN_PATH}/api/config`;
  const state = {
    accessCode: '', schema: null, values: {}, baselineValues: {}, settings: {},
    baselineSettings: {}, revision: '', configuredSecrets: new Set(), forced: new Map(),
    definitions: new Map(), busy: false, search: '', activeSection: ''
  };

  const byId = id => document.getElementById(id);
  const landingPage = byId('landingPage');
  const configPage = byId('configPage');
  const authPanel = byId('authPanel');
  const authForm = byId('authForm');
  const accessCodeInput = byId('accessCode');
  const unlockButton = byId('unlockButton');
  const workspace = byId('workspace');
  const searchInput = byId('searchInput');
  const refreshButton = byId('refreshButton');
  const saveButton = byId('saveButton');
  const sectionNav = byId('sectionNav');
  const configSections = byId('configSections');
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
    return path.split('.').reduce((value, key) => value && Object.prototype.hasOwnProperty.call(value, key) ? value[key] : undefined, object);
  }

  function setPath(object, path, value) {
    const parts = path.split('.');
    let parent = object;
    for (const part of parts.slice(0, -1)) {
      if (!parent[part] || typeof parent[part] !== 'object' || Array.isArray(parent[part])) parent[part] = {};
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
    const headers = { Authorization: `Bearer ${state.accessCode}`, Accept: 'application/json' };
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

  function markBusy(busy) {
    state.busy = busy;
    unlockButton.disabled = busy;
    refreshButton.disabled = busy;
    updateDirtyState();
  }

  function updateDirtyState() {
    const dirty = isDirty();
    dirtyState.textContent = dirty ? '有未保存修改' : '配置已保存';
    dirtyState.className = `dirty-state${dirty ? ' dirty' : ''}`;
    savedState.textContent = dirty ? '未保存' : state.revision ? '已保存' : '尚未加载';
    savedState.className = `state-pill${dirty ? ' dirty' : state.revision ? ' saved' : ''}`;
    saveButton.disabled = state.busy || !state.revision || !dirty;
  }

  function isDirty() {
    if (!state.schema) return false;
    for (const [path, definition] of state.definitions) {
      if (definition.type === 'object' || state.forced.has(path) || definition.invisible) continue;
      const value = getPath(state.values, path);
      const baseline = getPath(state.baselineValues, path);
      if (!(definition.secret && value === '') && !sameValue(value, baseline)) return true;
    }
    for (const input of workspace.querySelectorAll('[data-clear-secret-path]:checked')) return true;
    for (const key of ['enabled', 'platforms', 'self_id', 'video_mode', 'image_mode', 'public_base_url']) {
      if (!sameValue(state.settings[key], state.baselineSettings[key])) return true;
    }
    return false;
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
      input.type = 'checkbox'; input.checked = value === true; input.disabled = true;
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
    if (Array.isArray(current) && current.length && typeof current[0] === 'number') return Number.isInteger(current[0]) ? 'int' : 'float';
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
      const optionLabel = Array.isArray(definition.labels) && definition.labels[index] !== undefined ? definition.labels[index] : option;
      label.append(checkbox, element('span', '', optionLabel));
      choices.append(label);
    }
    return choices;
  }

  function buildControl(path, definition, field) {
    const value = getPath(state.values, path);
    const forcedEntry = state.forced.get(path);
    if (forcedEntry) {
      field.classList.add('locked-card');
      const badge = element('span', 'forced-badge', `已锁定 · ${forcedEntry.reason}`);
      field.querySelector('.field-title-row').append(badge);
      field.append(forcedControl(path, definition, forcedEntry.value));
      return;
    }

    if (definition.type === 'object') {
      const children = element('div', 'field-list');
      for (const [key, childDefinition] of Object.entries(definition.items || {})) {
        children.append(buildField(key, childDefinition, path));
      }
      field.append(children);
      return;
    }

    const control = element('div', 'field-control');
    if (definition.type === 'bool') {
      const label = element('label', 'choice');
      const checkbox = element('input');
      checkbox.type = 'checkbox'; checkbox.checked = value === true;
      checkbox.dataset.path = path; checkbox.dataset.kind = 'scalar';
      label.append(checkbox, element('span', '', value === true ? '启用' : '关闭'));
      label.addEventListener('change', () => { label.lastChild.textContent = checkbox.checked ? '启用' : '关闭'; });
      control.append(label);
    } else if (definition.type === 'string' && Array.isArray(definition.options)) {
      const select = element('select');
      select.dataset.path = path; select.dataset.kind = 'scalar';
      definition.options.forEach((option, index) => {
        const item = element('option', '', Array.isArray(definition.labels) && definition.labels[index] !== undefined ? definition.labels[index] : option);
        item.value = String(option);
        if (sameValue(option, value)) item.selected = true;
        select.append(item);
      });
      control.append(select);
    } else if (definition.type === 'string') {
      if (definition.secret) {
        const line = element('div', 'secret-line');
        const input = textInput(path, 'password', '', '留空表示保留已保存凭据');
        input.autocomplete = 'new-password'; input.spellcheck = false;
        line.append(input);
        if (state.configuredSecrets.has(path)) line.append(element('span', 'secret-status', '已配置'));
        control.append(line);
        const clearLabel = element('label', 'secret-clear');
        const clear = element('input');
        clear.type = 'checkbox'; clear.dataset.clearSecretPath = path;
        clear.addEventListener('change', () => {
          if (clear.checked) { input.value = ''; setPath(state.values, path, ''); }
          input.disabled = clear.checked;
          updateDirtyState();
        });
        input.addEventListener('input', () => {
          if (clear.checked) clear.checked = false;
          input.disabled = false;
        });
        clearLabel.append(clear, element('span', '', '清除已保存凭据'));
        control.append(clearLabel);
      } else {
        const input = textInput(path, 'text', value);
        if (definition._special === 'select_provider') input.placeholder = '可填写 AstrBot 中已配置的提供商 ID';
        control.append(input);
      }
    } else if (definition.type === 'int' || definition.type === 'float') {
      const row = element('div', 'number-row');
      const input = element('input');
      input.type = 'number'; input.dataset.path = path; input.dataset.kind = 'scalar';
      const min = definition.min !== undefined ? definition.min : definition.slider && definition.slider.min;
      const max = definition.max !== undefined ? definition.max : definition.slider && definition.slider.max;
      if (min !== undefined) input.min = String(min);
      if (max !== undefined) input.max = String(max);
      input.step = definition.type === 'int' ? '1' : String(definition.slider && definition.slider.step !== undefined ? definition.slider.step : 'any');
      input.value = value === undefined || value === null ? '' : String(value);
      row.append(input);
      if (definition.slider && definition.slider.min !== undefined && definition.slider.max !== undefined) {
        const range = element('input');
        range.type = 'range'; range.min = String(definition.slider.min); range.max = String(definition.slider.max);
        range.step = String(definition.slider.step !== undefined ? definition.slider.step : 1);
        range.value = String(value === undefined || value === null ? definition.slider.min : value);
        range.dataset.sliderPath = path;
        range.setAttribute('aria-label', `${definition.description || path}滑块`);
        range.addEventListener('input', () => { input.value = range.value; input.dispatchEvent(new Event('input', {bubbles:true})); });
        input.addEventListener('input', () => { if (input.value !== '') range.value = input.value; });
        row.append(range);
      }
      control.append(row);
    } else if (definition.type === 'list' && Array.isArray(definition.options)) {
      control.append(makeListOptions(path, definition, value));
    } else if (definition.type === 'list') {
      const textarea = element('textarea');
      textarea.dataset.path = path; textarea.dataset.kind = 'list-text';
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
      const hint = element('small', 'field-hint', '凭据不会从服务端回显；留空保留现有值，只有勾选清除才会删除。');
      field.append(hint);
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
    field.dataset.path = path;

    const titleRow = element('div', 'field-title-row');
    const title = element('div');
    title.append(element('span', 'field-label', definition.description || key));
    title.append(element('code', 'field-path', path));
    titleRow.append(title);
    field.append(titleRow);
    if (definition.hint) field.append(element('p', 'field-hint', definition.hint));
    buildControl(path, definition, field);
    return field;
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
      const button = element('button', 'nav-button', definition.description || key);
      button.type = 'button'; button.dataset.section = key;
      button.addEventListener('click', () => activateSection(key, true));
      sectionNav.append(button);

      const section = element('section', 'section-card panel');
      section.id = sectionId; section.dataset.sectionKey = key;
      const header = element('header', 'section-header');
      header.append(element('h2', '', definition.description || key));
      if (definition.hint) header.append(element('p', 'muted', definition.hint));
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
    if (videoMode) videoMode.value = ['url_and_link', 'url_only', 'server_and_link', 'server_only', 'upload_and_link', 'link_only', 'markdown_links', 'cover_copy_links'].includes(state.settings.video_mode)
      ? state.settings.video_mode : 'url_and_link';
    for (const checkbox of workspace.querySelectorAll('[data-path="settings.platforms"]')) {
      checkbox.checked = Array.isArray(state.settings.platforms) && state.settings.platforms.includes(checkbox.value);
    }
  }

  function conditionMatches(field) {
    if (!field.dataset.condition) return true;
    let condition;
    try { condition = JSON.parse(field.dataset.condition); } catch (_) { return true; }
    const siblingValues = getPath(state.values, field.dataset.parentPath || '');
    return Object.entries(condition).every(([name, expected]) => sameValue(siblingValues && siblingValues[name], expected));
  }

  function applyConditionsAndSearch() {
    const query = state.search.trim().toLocaleLowerCase();
    const sectionHasVisibleMatch = new Map();
    for (const section of configSections.querySelectorAll('.section-card')) {
      const fields = Array.from(section.querySelectorAll('.field-card'));
      const visibility = new Map();
      for (const field of fields) {
        const parent = field.parentElement.closest('.field-card');
        const ownCondition = conditionMatches(field) && field.dataset.invisible !== 'true';
        // 搜索不能因父级标题未命中而隐藏命中的子字段；但仍尊重父级条件和 invisible。
        const parentCondition = !parent || (conditionMatches(parent) && parent.dataset.invisible !== 'true');
        const searchMatch = !query || field.dataset.search.includes(query);
        visibility.set(field, ownCondition && parentCondition && searchMatch);
      }
      // A matching nested field keeps its object ancestors visible during search.
      for (const field of fields.slice().reverse()) {
        const descendants = Array.from(field.querySelectorAll('.field-card'));
        if (query && descendants.some(child => visibility.get(child) === true) && conditionMatches(field) && field.dataset.invisible !== 'true') {
          visibility.set(field, true);
        }
      }
      for (const field of fields) field.hidden = visibility.get(field) !== true;
      const anyVisible = fields.some(field => !field.hidden && !field.parentElement.closest('.field-card')) || fields.some(field => !field.hidden);
      section.hidden = Boolean(query) && !anyVisible;
      sectionHasVisibleMatch.set(section.dataset.sectionKey, !section.hidden);
    }
    for (const button of sectionNav.querySelectorAll('[data-section]')) {
      button.hidden = Boolean(query) && !sectionHasVisibleMatch.get(button.dataset.section);
    }
    if (query) {
      const exact = Array.from(configSections.querySelectorAll('.field-card')).find(field => field.dataset.fieldPath.toLocaleLowerCase() === query && !field.hidden);
      if (exact) {
        const section = exact.closest('.section-card');
        activateSection(section.dataset.sectionKey, false);
        exact.scrollIntoView({block:'center', behavior:'smooth'});
      }
    }
  }

  function activateSection(key, scroll) {
    if (!key) return;
    state.activeSection = key;
    for (const button of sectionNav.querySelectorAll('[data-section]')) button.classList.toggle('active', button.dataset.section === key);
    if (scroll) {
      const section = byId(`section-${key}`);
      if (section) section.scrollIntoView({behavior:'smooth', block:'start'});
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
      state.settings.video_mode = ['url_and_link', 'url_only', 'server_and_link', 'server_only', 'upload_and_link', 'link_only', 'markdown_links', 'cover_copy_links'].includes(control.value)
        ? control.value : 'url_and_link';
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
      const checked = Array.from(workspace.querySelectorAll('[data-path]')).filter(item => item.dataset.path === path && item.dataset.kind === 'option' && item.checked);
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
        if (typeof value !== 'number' || !Number.isFinite(value) || definition.type === 'int' && !Number.isInteger(value)) {
          throw new Error(`${definition.description || path}必须填写有效数字。`);
        }
        const min = definition.min !== undefined ? definition.min : definition.slider && definition.slider.min;
        const max = definition.max !== undefined ? definition.max : definition.slider && definition.slider.max;
        if (min !== undefined && value < min || max !== undefined && value > max) throw new Error(`${definition.description || path}超出允许范围。`);
      }
      if (definition.type === 'list' && !Array.isArray(value)) throw new Error(`${definition.description || path}格式无效。`);
      if (definition.type === 'list' && !definition.options) {
        const itemType = itemValueType(definition, getPath(state.baselineValues, path));
        if (value.some(item => itemType === 'int' ? !Number.isInteger(item) : itemType === 'float' ? !Number.isFinite(item) : typeof item !== 'string')) {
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
    for (const key of ['enabled', 'platforms', 'self_id', 'video_mode', 'image_mode', 'public_base_url']) {
      if (!sameValue(state.settings[key], state.baselineSettings[key])) settings[key] = clone(state.settings[key]);
    }
    return {changes, clearSecrets, settings};
  }

  function hydrate(payload) {
    state.schema = payload.schema;
    state.values = clone(payload.values || {});
    state.baselineValues = clone(payload.values || {});
    state.settings = clone(payload.settings || {enabled:false, platforms:['qq'], self_id:'', video_mode:'url_and_link', image_mode:'original', public_base_url:''});
    state.baselineSettings = clone(state.settings);
    state.revision = payload.revision;
    state.configuredSecrets = new Set(Array.isArray(payload.configuredSecrets) ? payload.configuredSecrets : []);
    state.forced = new Map((Array.isArray(payload.forced) ? payload.forced : []).map(item => [item.path, item]));
    const canReload=payload.runtime && payload.runtime.pluginSettingsApply==='next_message';
    byId('applySummary').textContent=canReload ? '媒体配置将在下一条链接处理前安全重载；不会中断正在处理的消息。' : '当前机器人仍使用旧运行版本；新配置需一次受控重启读取，网页不会重启。';
    const capability=document.getElementById('tool-capability');
    if (capability) capability.textContent='文字转图使用Pillow，不依赖浏览器。浏览器自动化仅涉及仓库README截图，目前尚未适配；'+
      (payload.runtime && payload.runtime.ffmpeg==='private_tools_installed' ? 'ffmpeg私有工具已安装，本地合并/转换需新版运行时接管后使用；网络取流仍由Python处理。' : 'ffmpeg工具尚未就绪，相关媒体转换暂不可用。');
    renderSchema();
    workspace.hidden = false;
    authPanel.hidden = true;
    updateDirtyState();
  }

  async function loadConfig(preserveMessage = false) {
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
        workspace.hidden = true;
        authPanel.hidden = false;
        showMessage(error.message || '访问码无效或无权访问，请重新输入。', 'error');
      } else {
        showMessage(error.message || '读取配置失败。', 'error');
      }
    } finally {
      markBusy(false);
    }
  }

  async function unlock() {
    const entered = accessCodeInput.value;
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
  refreshButton.addEventListener('click', () => {
    if (isDirty() && !window.confirm('当前有未保存的修改，刷新配置会丢弃这些修改。是否继续？')) return;
    showMessage('', '');
    loadConfig(false);
  });
  searchInput.addEventListener('input', () => {
    state.search = searchInput.value;
    applyConditionsAndSearch();
  });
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

  const normalizedPath = window.location.pathname.replace(/\/+$/, '') || '/';
  if (normalizedPath === '/astrbot') {
    landingPage.hidden = false;
    configPage.hidden = true;
  } else {
    configPage.hidden = false;
    landingPage.hidden = true;
  }
})();
