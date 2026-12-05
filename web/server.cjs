'use strict';
// 原版配置定义的独立 Web 适配，不调用 AstrBot 服务、不修改插件源码。
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');

const PLUGIN = 'astrbot_plugin_media_parser';
const LIMIT = 256 * 1024;
const ALLOWED_HOSTS = new Set(['192.168.8.28:9090', '127.0.0.1:9090', 'localhost:9090', '[::1]:9090',
  'bncr.cucc.734000.xyz:2083', 'bncr.cucc.734000.xyz']);
const OWN = (object, key) => Object.prototype.hasOwnProperty.call(object, key);
const BAD_KEYS = new Set(['__proto__', 'prototype', 'constructor']);
const clone = value => JSON.parse(JSON.stringify(value));
const isObject = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const VIDEO_MODES = ['url_and_link', 'url_only', 'server_and_link', 'server_only', 'upload_and_link', 'link_only', 'markdown_links', 'cover_copy_links'];
const IMAGE_MODES = ['original', 'markdown_album'];
function normalizeVideoMode(value) {
  // video_and_link 是旧值，语义改为“平台从直链自行拉取视频，并追加直链”。
  const text = String(value || '').trim();
  if (text === 'video_and_link') return 'url_and_link';
  return VIDEO_MODES.includes(text) ? text : 'url_and_link';
}
function normalizeImageMode(value) {
  const text = String(value || '').trim();
  return IMAGE_MODES.includes(text) ? text : 'original';
}
function normalizePublicBase(value, strict = false) {
  const text = String(value ?? '').trim();
  if (!text) return '';
  try {
    const parsed = new URL(text);
    if (!['http:', 'https:'].includes(parsed.protocol) || !parsed.hostname
        || parsed.search || parsed.hash || parsed.username || parsed.password) throw new Error('bad');
    return (parsed.origin + parsed.pathname).replace(/\/+$/, '');
  } catch (_) {
    if (strict) throw error(422, '媒体公网访问地址需为有效的 http(s) 地址');
    return '';
  }
}
function error(status, message) { return Object.assign(new Error(message), {status}); }
function inside(root, target) {
  const relative = path.relative(root, target);
  return !relative.startsWith('..' + path.sep) && relative !== '..' && !path.isAbsolute(relative);
}

function createStore(root) {
  root = path.resolve(root);
  if (!fs.statSync(root).isDirectory() || fs.realpathSync(root) !== root) throw error(503, '数据根目录无效');
  function safe(relative) {
    const full = path.resolve(root, relative);
    if (!inside(root, full)) throw error(422, '配置路径越界');
    let current = root;
    for (const part of path.relative(root, full).split(path.sep).filter(Boolean)) {
      current = path.join(current, part);
      if (fs.existsSync(current)) {
        if (fs.lstatSync(current).isSymbolicLink() || !inside(root, fs.realpathSync(current))) throw error(422, '不允许符号链接配置路径');
      }
    }
    return full;
  }
  function read(relative, fallback) {
    const file = safe(relative);
    if (!fs.existsSync(file)) return fallback;
    if (!fs.statSync(file).isFile() || fs.statSync(file).size > 2 * 1024 * 1024) throw error(503, '配置文件格式或大小异常');
    const result = JSON.parse(fs.readFileSync(file, 'utf8'));
    if (!isObject(result)) throw error(503, '配置必须是JSON对象');
    return result;
  }
  function atomic(relative, value) {
    const file = safe(relative);
    fs.mkdirSync(path.dirname(file), {recursive:true, mode:0o700});
    safe(relative);
    const temporary = safe(path.relative(root, path.join(path.dirname(file), '.web-' + crypto.randomBytes(12).toString('hex') + '.tmp')));
    let fd;
    try {
      fd = fs.openSync(temporary, 'wx', 0o600);
      fs.writeFileSync(fd, JSON.stringify(value, null, 2) + '\n');
      fs.fsyncSync(fd);
      fs.closeSync(fd); fd = undefined;
      safe(relative);
      fs.renameSync(temporary, file);
    } finally {
      if (fd !== undefined) fs.closeSync(fd);
      if (fs.existsSync(temporary)) fs.unlinkSync(temporary);
    }
  }
  return {root, safe, read, atomic};
}

function defaults(schema) {
  const result = {};
  for (const [name, definition] of Object.entries(schema)) {
    if (BAD_KEYS.has(name)) throw error(503, '配置定义包含不安全字段');
    if (OWN(definition, 'default')) result[name] = clone(definition.default);
    else if (definition.type === 'object') result[name] = defaults(definition.items || {});
  }
  return result;
}
function merge(base, overlay) {
  const result = clone(base);
  for (const [key, value] of Object.entries(overlay)) {
    if (BAD_KEYS.has(key)) throw error(422, '不允许该配置字段');
    result[key] = isObject(value) && isObject(result[key]) ? merge(result[key], value) : clone(value);
  }
  return result;
}
function get(object, dotted) { return dotted.split('.').reduce((value, key) => value && OWN(value, key) ? value[key] : undefined, object); }
function set(object, dotted, value) {
  const parts = dotted.split('.');
  let parent = object;
  for (const key of parts.slice(0,-1)) { if (!isObject(parent[key])) parent[key] = {}; parent = parent[key]; }
  parent[parts.at(-1)] = value;
}
function secret(name, definition) {
  return definition.type === 'string' && (definition.secret === true || /cookie|password|api_key|access_token|refresh_token|secret/i.test(name));
}
function definitionMap(schema, prefix='', result = new Map()) {
  for (const [name, definition] of Object.entries(schema)) {
    const full = prefix ? prefix + '.' + name : name;
    result.set(full, {...definition, secret:secret(name, definition)});
    if (definition.type === 'object') definitionMap(definition.items || {}, full, result);
  }
  return result;
}
function forcedValues(root) {
  return [
    {path:'download.cache_dir', value:path.join(root,'data/plugin_data',PLUGIN,'cache'), reason:'缓存固定在插件专属数据目录'},
    {path:'translation.enable', value:false, reason:'当前兼容层未适配翻译提供商'},
    {path:'translation.summary_categories', value:[], reason:'当前兼容层未适配内容总结'},
    {path:'message.reaction.enable', value:false, reason:'当前兼容层未适配协议表情回应'},
    {path:'bilibili_enhanced.admin_assist.enable', value:false, reason:'当前兼容层未启用管理员扫码协助'}
  ];
}

function validateLeaf(value, definition, full) {
  const type = definition.type;
  if (type === 'bool' && typeof value !== 'boolean') throw error(422, full + ' 必须为开关');
  if (type === 'string' && (typeof value !== 'string' || value.length > 16384)) throw error(422, full + ' 必须为有效文本');
  if (type === 'int' || type === 'float') {
    if (typeof value !== 'number' || !Number.isFinite(value) || type === 'int' && !Number.isInteger(value)) throw error(422, full + ' 必须为有效数字');
    const min = definition.min ?? definition.slider?.min;
    const max = definition.max ?? definition.slider?.max;
    if (min !== undefined && value < min || max !== undefined && value > max) throw error(422, full + ' 超出允许范围');
  }
  if (type === 'list') {
    if (!Array.isArray(value) || value.length > 300) throw error(422, full + ' 必须为有效列表');
    if (definition.options) {
      if (value.some(item => !definition.options.includes(item))) throw error(422, full + ' 包含未知选项');
    } else {
      for (const item of value) validateLeaf(item, definition.items || {type:'string'}, full);
    }
  }
  if (!['bool','string','int','float','list'].includes(type)) throw error(422, full + ' 不支持此字段类型');
  if (type !== 'list' && definition.options && !definition.options.includes(value)) throw error(422, full + ' 不是有效选项');
}

function createConfigService(root) {
  const store = createStore(root);
  const relative = 'data/config/' + PLUGIN + '_config.json';
  const schemaPath = 'plugins/' + PLUGIN + '/_conf_schema.json';
  function runtimeState() {
    const status=store.read('runtime-status.json',{});
    const active=Number.isInteger(status.pid) && status.pid>0 && fs.existsSync('/proc/'+status.pid+'/status');
    return {pluginSettingsApply:active && status.runtime_version>=2 && status.config_reload==='next_message' ? 'next_message' : 'restart_required',
      bridgeSettingsApply:'next_message',restartPerformed:false,
      browser:'not_adapted',
      ffmpeg:fs.existsSync(store.safe('tools/ffmpeg/launch.json')) ? 'private_tools_installed' : 'not_installed',
      supportVersion:typeof status.support_version==='string'?status.support_version:'',
      runtimeVersion:active?status.runtime_version || 1:1};
  }
  function snapshot() {
    const schema = store.read(schemaPath, null);
    if (!schema) throw error(503,'原版配置定义未安装');
    const overrides = store.read(relative, {});
    const settings = store.read('settings.json', {});
    const revision = crypto.createHash('sha256').update(JSON.stringify({schema, overrides, settings})).digest('hex');
    return {schema,overrides,settings,revision};
  }
  function state() {
    const current = snapshot();
    const map = definitionMap(current.schema);
    const schema = clone(current.schema);
    // 媒体中转已由 BNCR 公网媒体路由实现，仅作为原始 CDN 远程上传失败后的后备。
    if (schema.media_relay && schema.media_relay.items) {
      schema.media_relay.hint = '仅作为 QQbot 远程上传失败后的后备：本机缓存文件通过公网媒体路由交给平台拉取；不会强制下载所有媒体。';
      schema.media_relay.items.enable.hint = '启用后，原始 CDN 远程拉取失败时，自动改用本机公网媒体地址作为后备。';
      schema.media_relay.items.callback_url.hint = '填公网根地址，如 https://bncr.cucc.734000.xyz:2083；留空时使用“媒体公网访问地址”。';
      schema.media_relay.items.ttl.hint = '公网中转链接有效期，最小 30 秒；建议至少 300 秒。';
    }
    // 将敏感字段标记补到发给浏览器的schema，但不修改磁盘原版定义。
    for (const [full, definition] of map) {
      if (!definition.secret) continue;
      let parent = schema;
      const parts = full.split('.');
      for (const key of parts.slice(0,-1)) parent = parent[key].items;
      parent[parts.at(-1)].secret = true;
    }
    // 只发送schema中已声明的字段，丢弃旧配置中未声明的字段以免泄漏凭据。
    const effective = merge(defaults(current.schema), current.overrides);
    const values = {};
    const configuredSecrets = [];
    for (const [full, definition] of map) {
      if (definition.type === 'object') continue;
      const value = get(effective, full);
      if (definition.secret) {
        if (value) configuredSecrets.push(full);
        set(values, full, '');
      } else if (value !== undefined) set(values, full, value);
    }
    const forced = forcedValues(store.root);
    for (const entry of forced) set(values, entry.path, entry.value);
    const settings = {enabled:current.settings.enabled === true,
      platforms:Array.isArray(current.settings.platforms) ? current.settings.platforms : [],
      self_id:String(current.settings.self_id || ''),
      video_mode:normalizeVideoMode(current.settings.video_mode),
      image_mode:normalizeImageMode(current.settings.image_mode),
      public_base_url:normalizePublicBase(current.settings.public_base_url)};
    return {plugin:PLUGIN,schema,values,configuredSecrets,forced,settings,revision:current.revision,
      runtime:runtimeState()};
  }
  function save(payload) {
    if (!isObject(payload) || Object.keys(payload).some(key => !['revision','changes','clearSecrets','settings'].includes(key))) throw error(422,'未知的保存参数');
    const current = snapshot();
    if (payload.revision !== current.revision) throw error(409,'配置已被其他窗口修改，请刷新后重试');
    const changes = payload.changes ?? {};
    const clearSecrets = payload.clearSecrets ?? [];
    const bridge = payload.settings ?? {};
    if (!isObject(changes) || !isObject(bridge) || !Array.isArray(clearSecrets) || clearSecrets.some(p => typeof p !== 'string')) throw error(422,'配置提交格式错误');
    const map = definitionMap(current.schema);
    const forced = new Set(forcedValues(store.root).map(entry => entry.path));
    const next = clone(current.overrides);
    let pluginChanged = false;
    function apply(change, schema, prefix='') {
      for (const [name,value] of Object.entries(change)) {
        if (BAD_KEYS.has(name) || !OWN(schema,name)) throw error(422,'未知配置字段');
        const definition = schema[name];
        const full = prefix ? prefix + '.' + name : name;
        if (definition.type === 'object') {
          if (!isObject(value)) throw error(422,full + ' 必须为对象');
          apply(value, definition.items || {}, full); continue;
        }
        if (forced.has(full)) throw error(422,full + ' 由兼容层固定，不能修改');
        validateLeaf(value,definition,full);
        if (secret(name,definition) && value === '') continue;
        if (JSON.stringify(get(next,full)) !== JSON.stringify(value)) { set(next,full,value);pluginChanged=true; }
      }
    }
    apply(changes,current.schema);
    for (const full of clearSecrets) {
      if (!map.has(full) || !map.get(full).secret || forced.has(full)) throw error(422,'只能清除已声明的凭据字段');
      if (get(changes,full)) throw error(422,'不能同时设置和清除同一个凭据');
      if (get(next,full) !== '') { set(next,full,'');pluginChanged=true; }
    }
    const settings = clone(current.settings);
    for (const [key,value] of Object.entries(bridge)) {
      if (!['enabled','platforms','self_id','video_mode','image_mode','public_base_url'].includes(key)) throw error(422,'未知兼容层选项');
      if (key === 'enabled' && typeof value !== 'boolean') throw error(422,'启用选项必须为开关');
      if (key === 'platforms' && (!Array.isArray(value) || !value.length || new Set(value).size !== value.length || value.some(p => !['qq','qqBot','pgm'].includes(p)))) throw error(422,'请选择有效的平台，不能用空列表解除限制');
      if (key === 'self_id' && (typeof value !== 'string' || value.length > 128 || /[\x00-\x1f]/.test(value))) throw error(422,'机器人标识格式错误');
      if (key === 'video_mode' && !VIDEO_MODES.includes(value) && value !== 'video_and_link') throw error(422,'视频发送方式无效');
      if (key === 'image_mode' && !IMAGE_MODES.includes(value)) throw error(422,'图片发送方式无效');
      if (key === 'public_base_url') {
        if (typeof value !== 'string' || value.length > 500) throw error(422,'媒体公网访问地址格式错误');
        settings[key]=normalizePublicBase(value, true);
        continue;
      }
      settings[key]=value;
    }
    if (bridge.video_mode !== undefined) settings.video_mode = normalizeVideoMode(settings.video_mode);
    if (bridge.image_mode !== undefined) settings.image_mode = normalizeImageMode(settings.image_mode);
    const bridgeChanged = JSON.stringify(settings) !== JSON.stringify(current.settings);
    // 不将两个配置文件的独立原子替换谎称为跨文件事务。
    // 若第二个文件写入失败，尝试恢复第一个；始终向调用方报告失败。
    if (snapshot().revision !== current.revision) throw error(409,'配置刚刚发生变化，请刷新后重试');
    const hadOverrides = fs.existsSync(store.safe(relative));
    if (pluginChanged) store.atomic(relative,next);
    try { if (bridgeChanged) store.atomic('settings.json',settings); }
    catch (failure) {
      if (pluginChanged) {
        try { if (hadOverrides) store.atomic(relative,current.overrides);else fs.unlinkSync(store.safe(relative)); }
        catch (_) { throw error(500,'保存部分失败，恢复未完成，请检查专属配置；未重启服务'); }
      }
      throw failure;
    }
    const requiresRestart=pluginChanged && runtimeState().pluginSettingsApply!=='next_message' || OWN(bridge,'self_id') && bridge.self_id !== current.settings.self_id;
    return {ok:true,revision:snapshot().revision,requiresRestart,
      settingsApply:'next_message',message:requiresRestart ? '已保存。当前运行版本或机器人标识变更需要受控重启后读取；未自动重启。' : '已保存。配置将在下一条符合规则的消息处理前读取；正在处理的消息不受影响，未自动重启。'};
  }
  return {state,save,store};
}

function ensureAccessKey(root) {
  const store = createStore(root);
  const filename = store.safe('web/access-key');
  fs.mkdirSync(path.dirname(filename),{recursive:true,mode:0o700});
  if (!fs.existsSync(filename)) fs.writeFileSync(filename,crypto.randomBytes(32).toString('hex')+'\n',{mode:0o600,flag:'wx'});
  const key = fs.readFileSync(filename,'utf8').trim();
  if (!/^[a-f0-9]{64}$/.test(key)) throw error(503,'配置页面访问码格式异常');
  fs.chmodSync(filename,0o600);
  return key;
}

const MEDIA_NAME = /^media-[0-9a-f]{32}(?:\.[A-Za-z0-9]{1,12})?$/;
const MEDIA_TYPES = {'.mp4':'video/mp4','.m4v':'video/mp4','.mov':'video/quicktime','.webm':'video/webm',
  '.png':'image/png','.jpg':'image/jpeg','.jpeg':'image/jpeg','.gif':'image/gif','.webp':'image/webp','.bmp':'image/bmp',
  '.mp3':'audio/mpeg','.m4a':'audio/mp4','.wav':'audio/wav','.ogg':'audio/ogg','.flac':'audio/flac','.silk':'application/octet-stream'};

function sendMedia(req,res,store,filename) {
  if (!MEDIA_NAME.test(filename)) throw error(404,'媒体不存在');
  const file = store.safe('outbox/' + filename);
  if (!fs.existsSync(file) || fs.lstatSync(file).isSymbolicLink() || !fs.statSync(file).isFile()) throw error(404,'媒体不存在');
  const stat = fs.statSync(file);
  const ext = path.extname(filename).toLowerCase();
  const type = MEDIA_TYPES[ext] || 'application/octet-stream';
  let start = 0;
  let end = stat.size - 1;
  let status = 200;
  const range = String(req.headers.range || '');
  if (range) {
    const match = /^bytes=(\d*)-(\d*)$/.exec(range);
    if (!match) {
      res.writeHead(416, {'Content-Range':'bytes */' + stat.size,'Accept-Ranges':'bytes'});
      return res.end();
    }
    if (match[1]) start = Number(match[1]);
    if (match[2]) end = Number(match[2]);
    if (!match[1] && match[2]) { start = Math.max(0, stat.size - Number(match[2])); end = stat.size - 1; }
    if (!Number.isInteger(start) || !Number.isInteger(end) || start < 0 || end < start || start >= stat.size) {
      res.writeHead(416, {'Content-Range':'bytes */' + stat.size,'Accept-Ranges':'bytes'});
      return res.end();
    }
    end = Math.min(end, stat.size - 1);
    status = 206;
  }
  const length = end - start + 1;
  const headers = {
    'Content-Type': type,
    'Content-Length': String(length),
    'Accept-Ranges': 'bytes',
    'Cache-Control': 'private, max-age=900',
    'X-Content-Type-Options': 'nosniff',
    'Content-Disposition': 'inline; filename="' + filename + '"',
  };
  if (status === 206) headers['Content-Range'] = 'bytes ' + start + '-' + end + '/' + stat.size;
  res.writeHead(status, headers);
  if (req.method === 'HEAD' || length <= 0) return res.end();
  const stream = fs.createReadStream(file, {start, end});
  stream.on('error', () => { try { res.destroy(); } catch (_) {} });
  stream.pipe(res);
}

async function readBody(req) {
  if (req.body !== undefined) {
    const body = typeof req.body === 'string' ? req.body : JSON.stringify(req.body);
    if (Buffer.byteLength(body)>LIMIT) throw error(413,'提交内容过大');
    try { return JSON.parse(body); } catch (_) { throw error(400,'需要有效的JSON'); }
  }
  const length = Number(req.headers['content-length']);
  if (length > LIMIT) throw error(413,'提交内容过大');
  const chunks = []; let size=0;
  for await (const chunk of req) { size+=chunk.length;if (size>LIMIT) throw error(413,'提交内容过大');chunks.push(chunk); }
  try { return JSON.parse(Buffer.concat(chunks).toString('utf8')); } catch (_) { throw error(400,'需要有效的JSON'); }
}

function isTrustedLanIp(ip) {
  const addr = String(ip || "").trim().replace(/^::ffff:/i, "");
  const m = /^192\.168\.8\.(\d{1,3})$/.exec(addr);
  return Boolean(m && Number(m[1]) >= 0 && Number(m[1]) <= 255);
}

function createHandler({root,allowedHosts=ALLOWED_HOSTS}) {
  const service = createConfigService(root);
  const accessKey = ensureAccessKey(root);
  const hosts=new Set(allowedHosts);
  const failures = new Map();
  function reply(res,status,data,type='application/json; charset=utf-8') {
    res.writeHead(status,{'Content-Type':type,'Cache-Control':'no-store','X-Content-Type-Options':'nosniff',
      'Referrer-Policy':'no-referrer','X-Frame-Options':'DENY',
      'Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"});
    res.end(type.startsWith('application/json') ? JSON.stringify(data) : data);
  }
  return async function handler(req,res) {
    try {
      const url=new URL(req.originalUrl || req.url,'http://localhost');
      const mediaMatch=/^\/astrbot\/media\/([^/]+)$/.exec(url.pathname);
      if (mediaMatch && (req.method === 'GET' || req.method === 'HEAD')) {
        return sendMedia(req,res,service.store,decodeURIComponent(mediaMatch[1]));
      }
      const host=String(req.headers.host || '').toLowerCase();
      if (!hosts.has(host)) throw error(403,'此主机名不在允许范围');
      if (req.headers.origin && req.headers.origin !== 'http://'+host && req.headers.origin !== 'https://'+host) throw error(403,'拒绝跨站请求');
      const slug='/astrbot/'+PLUGIN;
      if (url.search) throw error(400,'此页面不接受查询参数；访问码请在页面输入');
      if (req.method === 'GET' && ['/astrbot','/astrbot/',slug,slug+'/'].includes(url.pathname)) {
        return reply(res,200,fs.readFileSync(service.store.safe('web/config.html')),'text/html; charset=utf-8');
      }
      const assets={'/astrbot/assets/config.js':['config.js','application/javascript; charset=utf-8'],
        '/astrbot/assets/config.css':['config.css','text/css; charset=utf-8']};
      if (req.method === 'GET' && OWN(assets,url.pathname)) {
        const [filename,type]=assets[url.pathname];return reply(res,200,fs.readFileSync(service.store.safe('web/'+filename)),type);
      }
      if (url.pathname !== slug+'/api/config') throw error(404,'未注册此插件配置页面');
      const ip=req.socket?.remoteAddress || 'unknown';
      const now=Date.now();
      if (failures.size>512) for (const [key,record] of failures) if (record.until<now) failures.delete(key);
      const bucket=failures.get(ip);
      if (bucket && bucket.until>now && bucket.count>=12) throw error(429,'尝试次数过多，请一分钟后重试');
      const lanTrusted = isTrustedLanIp(ip);
      if (!lanTrusted) {
        const provided=String(req.headers.authorization || '');
        const expected='Bearer '+accessKey;
        const a=Buffer.from(provided),b=Buffer.from(expected);
        if (a.length!==b.length || !crypto.timingSafeEqual(a,b)) {
          failures.set(ip,bucket && bucket.until>now ? {count:bucket.count+1,until:bucket.until} : {count:1,until:now+60000});
          throw error(401,'请输入有效的专属访问码');
        }
        failures.delete(ip);
      }
      if (req.method === 'GET') {
        const data = service.state();
        if (lanTrusted) data.lanBypass = true;
        return reply(res,200,data);
      }
      if (req.method !== 'POST') throw error(405,'不支持此请求方法');
      if (!req.headers.origin) throw error(403,'保存配置需要同源页面请求');
      if (!String(req.headers['content-type'] || '').toLowerCase().startsWith('application/json')) throw error(415,'保存需要JSON格式');
      const body=await readBody(req);
      return reply(res,200,service.save(body));
    } catch (failure) {
      const status=Number.isInteger(failure.status)?failure.status:500;
      return reply(res,status,{error:failure.status?failure.message:'配置服务暂时不可用；未执行重启，请检查专属配置文件'});
    }
  };
}
module.exports={createHandler,createConfigService,ensureAccessKey,defaults,merge};
