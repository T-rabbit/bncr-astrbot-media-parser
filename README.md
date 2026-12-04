# BNCR AstrBot Media Parser

在 **BNCR（无界）+ Bncr2python** 中运行 AstrBot 媒体解析插件的兼容入口。

这个仓库主要解决一件事：**订阅 BNCR 插件市场后，下载一个 `AstrBotMediaParser.py` 就能解析分享链接，并通过当前聊天平台发送图片、视频和文本。**

## 功能

- 支持抖音、B 站、小红书等上游 `astrbot_plugin_media_parser` 支持的分享链接；
- 同一群聊的多条链接可并发解析：宿主默认最多同时处理 6 条消息，不再被单一全局派发锁串行化；
- TikTok 短链在容器缺少系统 `curl` 时，使用带代理的 aiohttp 规范详情页回退抓取；TikTok 页面/媒体 CDN 被 WAF 或代理 IP 拦截时使用公开解析接口兜底，视频 Markdown 链接优先使用本机公网副本，避免 TikTok CDN 返回 403；
- QQBot/QQ 群聊、私聊和 pgm 等平台按触发消息原路由回复；
- 图片 Markdown：
  - 单图/多图统一 Markdown；
  - 多图统一约 `96px` 宽，放在同一行，由 QQ 客户端自动换行；
  - 优先使用原图 CDN，不走本服务器；
- 视频发送方式（在 `settings.json` 配置）：
  - `markdown_links`：单视频/多视频封面 + 点击播放 Markdown；
  - `link_only`：只发视频下载直链；
  - `cover_copy_links`：视频封面 + 可复制链接文本；
  - 以及远程直链、服务器直链、分片上传等模式；
- 图片/视频真实送达仍以聊天平台显示为准；插件不会把模拟测试当作真实送达。

## 插件市场安装

1. 打开 BNCR 的 **插件市场**；
2. 在订阅设置中添加本仓库地址：
   ```
   https://github.com/T-rabbit/bncr-astrbot-media-parser
   ```
   不要带末尾 `/`；
3. 刷新插件市场，下载 **AstrBotMediaParser**；
4. 重启 BNCR（Python 插件需要重启后加载）；
5. 给机器人发送任意支持的分享链接，或发送 `AstrBot兼容状态` 检查状态。

首次运行时，插件会从自身内置的支持包解出兼容库和固定版本上游插件到：

```
BncrData/astrbot-plugins/
  lib/
  plugins/astrbot_plugin_media_parser/
  web/
```

同时会在没有 `settings.json` 时自动创建默认配置，不需要再手动复制 `lib`、`deps` 或上游源码。

## 运行依赖

首次运行会尝试通过 BNCR 的 Python 环境自动安装：

- `aiohttp>=3.9`
- `pillow>=10`
- `cryptography>=43`

如果自动安装失败，进入 BNCR Python 环境手动安装：

```sh
python3 -m pip install --break-system-packages 'aiohttp>=3.9' 'pillow>=10' 'cryptography>=43'
```

`playwright`、`qrcode` 等上游可选功能没有强制安装；需要对应平台登录或浏览器截图时再按需补充。

## 配置

默认 `BncrData/astrbot-plugins/settings.json`：

```json
{
  "enabled": true,
  "platforms": ["qq", "qqBot", "pgm"],
  "self_id": "",
  "video_mode": "markdown_links",
  "image_mode": "markdown_album",
  "public_base_url": ""
}
```

字段说明：

| 字段 | 说明 |
| --- | --- |
| `enabled` | 是否启用解析；默认开启 |
| `platforms` | 允许触发的平台白名单；留空表示不限制 |
| `video_mode` | 视频发送方式，常用 `markdown_links`、`link_only`、`cover_copy_links`、`url_only` |
| `image_mode` | `original` 保持原版；`markdown_album` 单图/多图 Markdown |
| `public_base_url` | 仅服务器直链/本地图片中转回退使用；默认空 |

修改后下一条消息生效，不需要重启。配置格式错误时插件会返回处理失败提示，不会静默修改用户配置。

## 可选：网页配置

市场安装包默认只发布解析器单文件插件，配置通过 `settings.json` 修改。原项目的网页配置服务源码仍保留在仓库的 `web/` 和 `src/astrbot-config-*.js`，如需网页配置，可按 BNCR 插件目录部署伴生 JS 插件后重启；不部署网页服务不影响核心解析发送。

## 重要说明

- 这是 **有限 AstrBot API 兼容层**，不是完整 AstrBot，不保证任意 AstrBot 插件可运行。
- 上游 `astrbot_plugin_media_parser` 固定提交为 `0419d8263ccfe6d4cc68b0f93b3929b694a6d01e`，兼容适配在外部实现。
- 解析会访问原网站并把结果发到触发消息所在会话，请只在可信群聊/私聊中启用。
- QQ 官方 Markdown 不能内嵌视频播放器；封面点击播放/复制链接模式的实际交互受 QQ 客户端支持影响。
- 首次运行会自动解出支持文件；升级插件时请保持 `settings.json` 和 `data/` 用户数据不要删除。

## 开发构建

仓库源码用于维护和重新生成市场单文件插件：

```sh
python3 tools/build_plugin.py
node .github/workflows/generate_index.js
```

生成的单文件插件在：

```
plugins/python/AstrBotMediaParser.py
```

`publicFileIndex.json` 由官方索引生成器生成，并随仓库更新。

## 许可证与来源

- 本项目兼容层与打包产物按 **AGPL-3.0** 发布。
- 上游 `astrbot_plugin_media_parser` 作者：drdon1234，源仓库：<https://github.com/drdon1234/astrbot_plugin_media_parser>。
- 固定上游提交：`0419d8263ccfe6d4cc68b0f93b3929b694a6d01e`。
- 上游许可证和字体/资源许可证随仓库及支持包保留，详见 `LICENSE`、`NOTICE.md` 和 `upstream/astrbot_plugin_media_parser/LICENSE`。
