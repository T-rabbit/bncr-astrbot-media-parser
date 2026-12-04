/**
 * @author local
 * @name astrbot-config-access
 * @team 本地插件
 * @version 0.1.0
 * @description 管理员私聊获取AstrBot插件配置页面的专属访问码。
 * @rule ^AstrBot配置(入口|页面|访问码)$
 * @admin true
 * @service false
 * @public false
 * @disable false
 * @priority 100001
 */
'use strict';
module.exports=async sender => {
  if (!await sender.isAdmin()) return 'next';
  const group=String(sender.getGroupId() || '0');
  if (group !== '0') return sender.reply('访问码仅在管理员私聊中提供，请私聊发送“AstrBot配置入口”。');
  const fs=require('fs');
  const path=require('path');
  const root=path.resolve(process.cwd(),'BncrData/astrbot-plugins');
  const filename=path.join(root,'web/access-key');
  try {
    if (fs.lstatSync(filename).isSymbolicLink() || fs.realpathSync(filename)!==filename) throw new Error('路径无效');
    const key=fs.readFileSync(filename,'utf8').trim();
    if (!/^[a-f0-9]{64}$/.test(key)) throw new Error('访问码无效');
    return sender.reply('AstrBot插件配置页面：\nhttp://192.168.8.28:9090/astrbot/astrbot_plugin_media_parser\n\n专属访问码：\n'+key+'\n\n请只在可信内网使用，不要转发访问码。媒体参数保存后需重启BNCR读取，页面不会自动重启。');
  } catch (_) { return sender.reply('配置页面尚未就绪，未读取到有效访问码。'); }
};
