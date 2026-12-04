/**
 * @author local
 * @name astrbot-config-web
 * @team 本地插件
 * @version 0.1.0
 * @description 在9090/astrbot/插件名提供原版schema配置表单，不新建端口。
 * @service true
 * @admin true
 * @public false
 * @disable false
 * @priority 50
 */
'use strict';
const path = require('path');
const root = path.resolve(process.cwd(),'BncrData/astrbot-plugins');
const storage = sysMethod.SystemStorage || (sysMethod.SystemStorage = {});
const state = storage['astrbot-config-native-web'] || (storage['astrbot-config-native-web']={routers:new Set()});
try {
  if (typeof router === 'undefined' || typeof router.use !== 'function') throw new Error('原生路由不可用');
  const localRequire = require('module').createRequire(path.join(root,'web/server.cjs'));
  const filename = localRequire.resolve('./server.cjs');
  delete localRequire.cache[filename];
  const handler = localRequire('./server.cjs').createHandler({root});
  state.handler = handler;
  if (!state.routers.has(router)) {
    router.use('/astrbot',(req,res) => Promise.resolve(state.handler(req,res)).catch(() => {
      if (!res.headersSent) res.writeHead(503,{'Content-Type':'application/json; charset=utf-8','Cache-Control':'no-store'});
      res.end(JSON.stringify({error:'配置页面暂时不可用'}));
    }));
    state.routers.add(router);
  }
  state.ready=true;
  console.log('[astrbot-config-web] 配置路由已挂载 /astrbot/astrbot_plugin_media_parser');
} catch (_) {
  state.ready=false;
  state.handler=async (_req,res) => {
    res.writeHead(503,{'Content-Type':'application/json; charset=utf-8','Cache-Control':'no-store'});
    res.end(JSON.stringify({error:'配置页面初始化失败，请检查本插件专属文件'}));
  };
  console.error('[astrbot-config-web] 配置路由初始化失败');
}
