"""受限 AstrBot 插件宿主，负责显式加载、配置与生命周期管理。"""

import asyncio
from contextlib import nullcontext
import hashlib
import importlib.util
import inspect
import json
import logging
from pathlib import Path
import re
import sys


logger = logging.getLogger("bncr.astrbot.host")


async def _fetch_tiktok_page_with_aiohttp(parser, page_url: str):
    """TikTok 页面的 aiohttp 后备抓取；上游默认依赖系统 curl，容器里可能没有。"""
    import aiohttp
    from urllib.parse import urlsplit, urlunsplit

    headers = getattr(parser, "tiktok_headers", {})
    proxy = parser._get_proxy() if hasattr(parser, "_get_proxy") else None
    timeout = aiohttp.ClientTimeout(total=45)

    def usable(text: str) -> bool:
        return bool(text) and len(text) > 10000 and "Please wait..." not in text

    async with aiohttp.ClientSession(timeout=timeout, requote_redirect_url=False) as session:
        final_url = page_url
        try:
            async with session.get(page_url, headers=headers, proxy=proxy, allow_redirects=True) as response:
                final_url = str(response.url)
                text = await response.text()
                if response.status < 400 and usable(text):
                    return {"url": final_url, "html": text}
        except (aiohttp.ClientError, asyncio.TimeoutError):
            pass

        # TikTok 会对短链/无参数页面返回 WAF 的 Please wait 页面；带 webapp 参数
        # 的规范详情页在桌面 UA + 代理下通常能返回真实页面和 itemStruct。
        parsed = urlsplit(final_url or page_url)
        target = urlunsplit((parsed.scheme, parsed.netloc, parsed.path,
                             "is_from_webapp=1&sender_device=pc", ""))
        try:
            async with session.get(target, headers=headers, proxy=proxy, allow_redirects=True) as response:
                text = await response.text()
                if response.status < 400 and usable(text):
                    return {"url": str(response.url) or target, "html": text}
                return {"url": str(response.url) or target, "html": text} if text else None
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return None


def _extract_tiktok_cover_from_html(html: str) -> str:
    """从 TikTok 页面 JSON/meta 中提取封面地址（供 Markdown 视频封面展示）。"""
    if not html:
        return ""
    for pattern in (
        r'"originCover"\s*:\s*"([^"]+)"',
        r'"cover"\s*:\s*"(https?:[^"]+)"',
        r'property="og:image"\s+content="(https?://[^"]+)"',
    ):
        match = re.search(pattern, html)
        if match:
            raw = match.group(1).replace("\\u002F", "/").replace("\\/", "/")
            if raw.startswith(("http://", "https://")):
                return raw
    return ""


async def _fetch_tiktok_info_with_tikwm(parser, session, page_url: str):
    """TikTok 页面/媒体 CDN 被 WAF 或代理 IP 拦截时的公开 API 后备（支持视频与图文）。"""
    from urllib.parse import quote
    from media_links import add_tiktok_cover_hint

    proxy = parser._get_proxy() if hasattr(parser, "_get_proxy") else None
    api_url = "https://tikwm.com/api/?url=" + quote(page_url, safe="")
    try:
        async with session.get(
            api_url, proxy=proxy,
            headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"},
            timeout=25,
        ) as response:
            if response.status >= 400:
                return None
            payload = await response.json(content_type=None)
    except Exception:
        return None
    data = (payload or {}).get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        return None

    raw_images = data.get("images")
    gallery_images = []
    if isinstance(raw_images, list):
        for img in raw_images:
            img_url = str(img or "").strip()
            if img_url.startswith(("http://", "https://")) and img_url not in gallery_images:
                gallery_images.append(img_url)
    is_gallery = bool(gallery_images)

    video_candidates = []
    if not is_gallery:
        for key in ("hdplay", "play", "wmplay"):
            candidate = str(data.get(key) or "").strip()
            if candidate.startswith(("http://", "https://")) and candidate not in video_candidates:
                video_candidates.append(candidate)
        if not video_candidates:
            return None

    for cover_key in ("origin_cover", "cover", "ai_dynamic_cover"):
        cover_val = str(data.get(cover_key) or "").strip()
        if cover_val.startswith(("http://", "https://")):
            add_tiktok_cover_hint(cover_val)
            break

    author = data.get("author") if isinstance(data.get("author"), dict) else {}
    unique_id = str(author.get("unique_id") or "").strip()
    nickname = str(author.get("nickname") or "").strip()
    author_text = f"{nickname}(@{unique_id})" if unique_id else nickname
    return {
        "item_id": str(data.get("id") or ""),
        "title": str(data.get("title") or "TikTok"),
        "author": author_text or "TikTok",
        "author_avatar_url": str(author.get("avatar") or ""),
        "timestamp": parser._format_timestamp(data.get("create_time")),
        "video_url_list": video_candidates,
        "image_url_lists": [[img] for img in gallery_images],
        "is_gallery": is_gallery,
        "display_url": page_url,
        "user_agent": str(getattr(parser, "tiktok_headers", {}).get("User-Agent") or "Mozilla/5.0"),
        "use_image_proxy": bool(getattr(parser, "use_proxy", False)),
        "use_video_proxy": bool(getattr(parser, "use_proxy", False)),
        "proxy_url": proxy,
    }


def schema_defaults(schema: dict) -> dict:
    """提取 AstrBot 配置格式的默认值，不执行配置中的代码。"""
    result = {}
    for key, entry in schema.items():
        if not isinstance(entry, dict):
            continue
        if "default" in entry:
            result[key] = entry["default"]
        elif entry.get("type") == "object":
            result[key] = schema_defaults(entry.get("items", {}))
    return result


def merge_config(defaults: dict, overrides: dict) -> dict:
    """递归合并配置，显式空列表和 false 保持原意。"""
    merged = dict(defaults)
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = merge_config(merged[key], value)
        else:
            merged[key] = value
    return merged


class PluginHost:
    """只加载管理员指定且位于专属目录内的插件，不扫描或自动安装代码。"""

    def __init__(self, plugin_root: Path, data_root: Path, *, context=None,
                 self_id: str = "", timeout: float = 180, max_concurrency: int = 6,
                  runtime_root=None, config_transform=None, media_types=("image", "video"),
                  message_preprocessor=None):
        if Path(plugin_root).is_symlink() or Path(data_root).is_symlink():
            raise ValueError("插件和数据目录不能为符号链接")
        self.plugin_root = Path(plugin_root).resolve()
        self.data_root = Path(data_root).resolve()
        self.context = context
        self.self_id = self_id
        self.timeout = timeout
        self.runtime_root = Path(runtime_root).resolve() if runtime_root is not None else None
        self.config_transform = config_transform
        self.media_types = tuple(media_types)
        self.message_preprocessor = message_preprocessor
        if self.runtime_root is not None:
            if not self.data_root.is_relative_to(self.runtime_root) or not self.plugin_root.is_relative_to(self.runtime_root):
                raise ValueError("源码和运行数据必须位于插件专属目录内")
        self.instances = {}
        self._revisions = {}
        self._lock = asyncio.Lock()
        self._slots = asyncio.Semaphore(max_concurrency)
        # 同一插件的“取实例并登记活跃”只短暂串行；消息处理允许并发。
        # 配置热更新前等待所有正在使用旧实例的消息结束，避免中途卸载模块。
        self._load_gates = {}
        self._active_counts = {}
        self._active_condition = asyncio.Condition()
        self._closing = False

    async def _enter_active(self, plugin_name: str) -> None:
        async with self._active_condition:
            self._active_counts[plugin_name] = self._active_counts.get(plugin_name, 0) + 1

    async def _exit_active(self, plugin_name: str) -> None:
        async with self._active_condition:
            current = self._active_counts.get(plugin_name, 0)
            if current <= 1:
                self._active_counts.pop(plugin_name, None)
            else:
                self._active_counts[plugin_name] = current - 1
            self._active_condition.notify_all()

    async def _wait_active_zero(self, plugin_name: str) -> None:
        async with self._active_condition:
            while self._active_counts.get(plugin_name, 0):
                await self._active_condition.wait()

    def scope(self):
        """仅为本插件代码启用上下文写入保护，不改变共享进程环境。"""
        if self.runtime_root is None:
            return nullcontext()
        from runtime_scope import plugin_scope
        return plugin_scope(self.runtime_root)

    async def load(self, plugin_name: str):
        with self.scope():
            return await self._load(plugin_name)

    def get_config_revision(self, plugin_name: str):
        """仅返回已成功初始化的有效配置摘要，不暴露配置原值。"""
        return self._revisions.get(plugin_name)

    @staticmethod
    def _checked_path(root, *parts):
        """拒绝目录及文件符号链接，读取前同时校验解析后的边界。"""
        path = root
        if root.is_symlink():
            raise ValueError("配置或插件路径不能为符号链接")
        for part in parts:
            path = path / part
            if path.is_symlink():
                raise ValueError("配置或插件路径不能为符号链接")
        if not path.resolve().is_relative_to(root):
            raise ValueError("配置或插件路径越界")
        return path

    def _read_config(self, plugin_name, directory):
        schema_path = self._checked_path(directory, "_conf_schema.json")
        if schema_path.exists() and not schema_path.is_file():
            raise ValueError("插件 schema 必须为常规文件")
        schema = json.loads(schema_path.read_text()) if schema_path.is_file() else {}
        if not isinstance(schema, dict):
            raise ValueError("插件配置 schema 必须为 JSON 对象")
        config = schema_defaults(schema)
        override_path = self._checked_path(self.data_root, "config", f"{plugin_name}_config.json")
        if override_path.exists() and not override_path.is_file():
            raise ValueError("插件配置必须为常规文件")
        if override_path.is_file():
            override = json.loads(override_path.read_text())
            if not isinstance(override, dict):
                raise ValueError("插件配置必须为 JSON 对象")
            config = merge_config(config, override)
        if self.config_transform is not None:
            config = self.config_transform(plugin_name, config, self.data_root)
        if not isinstance(config, dict):
            raise ValueError("转换后的插件配置必须为 JSON 对象")
        serialized = json.dumps(config, sort_keys=True, ensure_ascii=False,
                                separators=(",", ":"), allow_nan=False)
        return config, hashlib.sha256(serialized.encode("utf-8")).hexdigest()

    @staticmethod
    def _unload_modules(module_name):
        for name in list(sys.modules):
            if name == module_name or name.startswith(module_name + "."):
                sys.modules.pop(name, None)

    async def _load(self, plugin_name: str, *, refresh=False):
        """载入一个包并等待初始化；失败后清理实例与本次导入的模块。"""
        from astrbot.api.star import Context, Star
        from astrbot.core.utils.astrbot_path import configure

        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,100}", plugin_name):
            raise ValueError("插件目录名必须为英文、数字或下划线")
        async with self._lock:
            if plugin_name in self.instances and not refresh:
                return self.instances[plugin_name]
            directory = self._checked_path(self.plugin_root, plugin_name)
            if not directory.is_relative_to(self.plugin_root) or directory == self.plugin_root:
                raise ValueError("插件目录越界")
            entry = self._checked_path(directory, "main.py")
            if not entry.is_file() or entry.is_symlink():
                raise FileNotFoundError("插件必须包含常规 main.py 文件")
            # 配置读取、转换和序列化全部成功后，才允许停止旧实例。
            config, revision = self._read_config(plugin_name, directory)
            if plugin_name in self.instances and self._revisions.get(plugin_name) == revision:
                return self.instances[plugin_name]
            module_name = "bncr_astrbot_" + hashlib.sha256(str(directory).encode()).hexdigest()[:16]
            if plugin_name in self.instances:
                # 新配置必须等旧配置的并发处理全部结束，再停止旧实例。
                await self._wait_active_zero(plugin_name)
                old_instance = self.instances[plugin_name]
                try:
                    terminate = getattr(old_instance, "terminate", None)
                    if terminate:
                        await terminate()
                finally:
                    self.instances.pop(plugin_name, None)
                    self._revisions.pop(plugin_name, None)
                    self._unload_modules(module_name)
            self.data_root.mkdir(parents=True, exist_ok=True)
            configure(self.data_root)
            # 使用虚拟包名，不把整个插件根目录加入 sys.path。
            spec = importlib.util.spec_from_file_location(module_name, entry,
                                                          submodule_search_locations=[str(directory)])
            module = importlib.util.module_from_spec(spec)
            instance = None
            try:
                sys.modules[module_name] = module
                spec.loader.exec_module(module)
                classes = [obj for obj in vars(module).values()
                           if inspect.isclass(obj) and obj is not Star
                           and issubclass(obj, Star) and obj.__module__ == module_name]
                if len(classes) != 1:
                    raise ValueError("当前宿主要求入口恰有一个 Star 插件类")
                cls = classes[0]
                context = self.context or Context()
                params = inspect.signature(cls).parameters
                instance = cls(context, config) if "config" in params else cls(context)
                initialize = getattr(instance, "initialize", None)
                if initialize:
                    await initialize()
                self._install_direct_link_hook(instance)
                self.instances[plugin_name] = instance
                self._revisions[plugin_name] = revision
                return instance
            except BaseException:
                try:
                    if instance is not None:
                        terminate = getattr(instance, "terminate", None)
                        if terminate:
                            try:
                                await terminate()
                            except Exception:
                                logger.exception("初始化失败后的插件清理异常")
                finally:
                    self._unload_modules(module_name)
                raise

    async def dispatch(self, plugin_name: str, sender):
        from media_links import clear_direct_links
        clear_direct_links()
        with self.scope():
            return await self._dispatch(plugin_name, sender)

    @staticmethod
    def _install_direct_link_hook(instance):
        """包装原版解析调用，记录本次视频CDN直链；不改上游源码。"""
        from media_links import (
            add_tiktok_cover_hint,
            get_tiktok_cover_hints,
            normalize_media_url,
            set_direct_links,
            set_image_links,
            set_video_cover_links,
            set_video_platforms,
        )

        manager = getattr(instance, "parser_manager", None)
        if manager is None or not hasattr(manager, "parse_text") or getattr(manager, "_bncr_direct_link_hook", False):
            return
        # 上游 TikTok 解析优先调用系统 curl 规避 WAF；容器通常没有 curl，
        # 在作用域内改用带代理的 aiohttp 页面抓取，仍把页面交给原解析逻辑。
        try:
            import types
            for parser in getattr(manager, "parsers", ()) or ():
                if getattr(parser, "name", "") == "tiktok":
                    parser.fetch_tiktok_page = types.MethodType(_fetch_tiktok_page_with_aiohttp, parser)
                    original_fetch_info = parser.fetch_tiktok_info

                    async def fetch_info_with_fallback(self, session, page_url, response_text=None, _original=original_fetch_info):
                        if response_text:
                            cover_hint = _extract_tiktok_cover_from_html(response_text)
                            if cover_hint:
                                add_tiktok_cover_hint(cover_hint)
                        result = await _original(session, page_url, response_text=response_text)
                        if result:
                            return result
                        return await _fetch_tiktok_info_with_tikwm(self, session, page_url)

                    parser.fetch_tiktok_info = types.MethodType(fetch_info_with_fallback, parser)
        except Exception:
            pass
        original = manager.parse_text

        async def recording_parse_text(text, *args, **kwargs):
            result = await original(text, *args, **kwargs)
            try:
                urls = []
                platforms = []
                image_urls = []
                video_covers = []
                tiktok_covers = get_tiktok_cover_hints()
                tiktok_cover_idx = 0
                for item in result or []:
                    if not isinstance(item, dict):
                        continue
                    platform_name = str(item.get("platform") or "").strip().lower()
                    item_video_count = 0
                    for group in item.get("video_urls") or []:
                        candidates = group if isinstance(group, (list, tuple)) else [group]
                        # 每个视频只保留第一条可直接访问的候选，避免把同一视频的 85 个清晰度全发出去。
                        for candidate in candidates:
                            normalized = normalize_media_url(candidate)
                            if normalized.startswith(("http://", "https://")):
                                urls.append(normalized)
                                platforms.append(platform_name)
                                item_video_count += 1
                                break
                    for group in item.get("image_urls") or []:
                        candidates = group if isinstance(group, (list, tuple)) else [group]
                        # 每个图片组只取第一条，保持解析顺序，供 Markdown 多图直接使用原图 CDN。
                        for candidate in candidates:
                            normalized = normalize_media_url(candidate)
                            if normalized.startswith(("http://", "https://")):
                                image_urls.append(normalized)
                                break
                    covers = []
                    for group in item.get("video_cover_urls") or []:
                        candidates = group if isinstance(group, (list, tuple)) else [group]
                        for candidate in candidates:
                            normalized = normalize_media_url(candidate)
                            if normalized.startswith(("http://", "https://")):
                                covers.append(normalized)
                                break
                    if not covers and platform_name == "tiktok" and item_video_count > 0 and tiktok_cover_idx < len(tiktok_covers):
                        covers.append(tiktok_covers[tiktok_cover_idx])
                        tiktok_cover_idx += 1
                    video_count = item_video_count or len(item.get("video_urls") or [])
                    if len(covers) == 1 and video_count > 1:
                        covers = covers * video_count
                    video_covers.extend(covers)
                set_direct_links(urls)
                set_video_platforms(platforms)
                set_image_links(image_urls)
                set_video_cover_links(video_covers)
            except Exception:
                pass
            return result

        manager.parse_text = recording_parse_text
        manager._bncr_direct_link_hook = True

    async def _dispatch(self, plugin_name: str, sender):
        """把 BNCR 消息交给插件；异步生成器产生的结果也必须真实发送。"""
        from astrbot.api.event import AstrMessageEvent
        from astrbot.api.star import iter_handlers

        async with self._slots:
            async with asyncio.timeout(self.timeout):
                gate = self._load_gates.setdefault(plugin_name, asyncio.Lock())
                async with gate:
                    if self._closing:
                        return None
                    instance = await self._load(plugin_name, refresh=True)
                    if self._closing:
                        return None
                    await self._enter_active(plugin_name)
                try:
                    if self.message_preprocessor is not None:
                        sender = await self.message_preprocessor(instance, sender)
                        if sender is None:
                            return None
                    event = AstrMessageEvent(sender, self_id=self.self_id,
                                             media_types=self.media_types, media_root=self.runtime_root)
                    for handler in iter_handlers(instance):
                        if not handler.matches(event):
                            continue
                        value = handler.callback(event)
                        if inspect.isasyncgen(value):
                            async for result in value:
                                if result is not None:
                                    await event.send(result)
                        elif inspect.isawaitable(value):
                            result = await value
                            if result is not None:
                                await event.send(result)
                        elif value is not None:
                            await event.send(value)
                        if event.is_stopped():
                            break
                    if event.get_result() is not None:
                        await event.send(event.get_result())
                    return event
                finally:
                    await self._exit_active(plugin_name)

    async def close(self):
        async with self._active_condition:
            self._closing = True
            while any(self._active_counts.values()):
                await self._active_condition.wait()
        with self.scope():
            await self._close()

    async def _close(self):
        """停止已加载插件；不删除插件、配置和用户缓存文件。"""
        async with self._lock:
            errors = []
            for name, instance in list(self.instances.items()):
                try:
                    terminate = getattr(instance, "terminate", None)
                    if terminate:
                        await terminate()
                except BaseException as exc:
                    errors.append(exc)
                finally:
                    self.instances.pop(name, None)
                    self._revisions.pop(name, None)
                    directory = self.plugin_root / name
                    module_name = "bncr_astrbot_" + hashlib.sha256(str(directory).encode()).hexdigest()[:16]
                    self._unload_modules(module_name)
            self._revisions.clear()
            if errors:
                raise errors[0]
