"""为异步平台发送保留本地媒体副本，并记录不含内容的回执摘要。"""

import asyncio
import json
from pathlib import Path
import re
import threading
import time
import uuid
from urllib.parse import urlparse

from media_links import get_direct_links, get_image_links, get_video_cover_links, get_video_platforms


_COPY_LOCK = threading.Lock()
_CLEANUP_TASKS = set()
_OWNED_NAME = re.compile(r"media-[0-9a-f]{32}(?:\.[A-Za-z0-9]{1,12})?$")
_MAX_FILE_BYTES = 512 * 1024 * 1024
_MAX_TOTAL_BYTES = 1024 * 1024 * 1024
_VIDEO_MODES = {"url_and_link", "url_only", "server_and_link", "server_only", "upload_and_link", "link_only", "markdown_links", "cover_copy_links"}


def _normalize_video_mode(value):
    # video_and_link 是旧值，语义改为“平台从直链自行拉取视频，并追加直链”。
    text = str(value or "").strip()
    if text == "video_and_link":
        return "url_and_link"
    return text if text in _VIDEO_MODES else "url_and_link"


class OutboxSender:
    """保留原 Sender 的路由与回复方法，不重新选择用户、群或机器人。"""

    def __init__(self, sender, root, *, retention_seconds=900, video_mode="url_and_link",
                 image_mode="original", public_base_url="", relay_enabled=False,
                 relay_base_url="", relay_ttl=300):
        self._sender = sender
        self._root = Path(root).resolve()
        self._retention = retention_seconds
        # url_and_link=原始CDN直链视频+发直链；url_only=原始CDN直链视频；server_and_link=本机公网直链视频+发直链；
        # server_only=本机公网直链视频；upload_and_link=QQ分片上传视频+发直链；link_only=只发直链
        self._video_mode = _normalize_video_mode(video_mode)
        self.image_mode = str(image_mode or "original")
        base = str(public_base_url or "").strip().rstrip("/")
        self._public_base_url = base if base.startswith(("http://", "https://")) else ""
        relay = str(relay_base_url or "").strip().rstrip("/")
        self._relay_enabled = relay_enabled is True
        self._relay_base_url = relay if relay.startswith(("http://", "https://")) else ""
        if self._relay_enabled and self._relay_base_url:
            try:
                self._retention = max(60, int(relay_ttl))
            except (TypeError, ValueError):
                self._retention = max(60, 300)
        self._links_sent = False
        self._video_index = 0
        self._markdown_pending_links = []

    def __getattr__(self, name):
        return getattr(self._sender, name)
    def _inbound_msg_id(self):
        """取当前入站消息的 scoped msgId，供 qqBot 走被动回复。"""
        raw = getattr(self._sender, "msgInfo", None)
        if not isinstance(raw, dict):
            return ""
        value = str(raw.get("msgId") or "").strip()
        return "" if value in {"", "0"} else value

    def _directory(self):
        directory = self._root / "outbox"
        if directory.is_symlink() or not directory.resolve().is_relative_to(self._root):
            raise ValueError("出站目录越界")
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        return directory

    def _purge_expired(self):
        directory = self._directory()
        cutoff = time.time() - self._retention
        for path in directory.iterdir():
            if not _OWNED_NAME.fullmatch(path.name) or path.is_symlink():
                continue
            if path.is_file() and path.stat().st_mtime <= cutoff:
                path.unlink()

    def _retain(self, source):
        with _COPY_LOCK:
            source = Path(source).resolve(strict=True)
            if not source.is_relative_to(self._root) or not source.is_file():
                raise ValueError("仅允许保留本插件目录内的媒体")
            self._purge_expired()
            directory = self._directory()
            size = source.stat().st_size
            total = sum(p.stat().st_size for p in directory.iterdir()
                        if p.is_file() and not p.is_symlink() and _OWNED_NAME.fullmatch(p.name))
            if size > _MAX_FILE_BYTES or total + size > _MAX_TOTAL_BYTES:
                raise RuntimeError("媒体过大或出站缓存容量不足，请等待过期清理")
            suffix = source.suffix if re.fullmatch(r"\.[A-Za-z0-9]{1,12}", source.suffix) else ""
            target = directory / f"media-{uuid.uuid4().hex}{suffix}"
            try:
                with source.open("rb") as original, target.open("xb") as output:
                    copied = 0
                    while chunk := original.read(1024 * 1024):
                        copied += len(chunk)
                        if copied > _MAX_FILE_BYTES or total + copied > _MAX_TOTAL_BYTES:
                            raise RuntimeError("媒体复制超出出站缓存上限")
                        output.write(chunk)
                target.chmod(0o600)
                return target
            except BaseException:
                if target.exists():
                    target.unlink()
                raise

    def _record(self, summary):
        # 只记录类型、资源形式和回执形状，不保存正文、URL、路径或收件人。
        target = self._root / "last-outgoing-media.json"
        temporary = self._root / f".outgoing-{uuid.uuid4().hex}.json"
        with temporary.open("x", encoding="utf-8") as stream:
            json.dump(summary, stream, ensure_ascii=False, indent=2)
        temporary.chmod(0o600)
        temporary.replace(target)

    async def _cleanup_later(self):
        await asyncio.sleep(self._retention + 1)
        try:
            await asyncio.to_thread(self._purge_expired)
        except OSError:
            # 下次本插件发送时仍会清理过期副本，不影响已发出的消息。
            return

    @staticmethod
    def _format_links(links):
        """把本次全部视频的下载直链合并成一条文本，多个视频按顺序逐行列出。"""
        if not links:
            return ""
        if len(links) == 1:
            return f"下载直链：{links[0]}"
        return "下载直链：\n" + "\n".join(links)

    @staticmethod
    def _markdown_image_size(path):
        """读取图片原始尺寸，供后续按多图/单图场景缩放。"""
        try:
            from PIL import Image
            with Image.open(path) as image:
                width, height = image.size
            if width <= 0 or height <= 0:
                return 0, 0
            return width, height
        except Exception:
            return 0, 0

    async def build_markdown_album(self, resources):
        """把一组图片转成 Markdown 多图消息；优先直接使用原图 CDN URL。

        原图 URL 数量和本次图片数量一致时，直接写解析器给出的
        douyinpic/bilivideo 等原图 CDN，不经过本机 outbox 或公网中转；
        数量不一致时才回退为本地副本 + `/astrbot/media`。
        """
        if self.image_mode != "markdown_album":
            return None
        resources = [str(resource or "").strip() for resource in (resources or ()) if str(resource or "").strip()]
        image_links = get_image_links()
        # 只在与本次图片数量一一对应时使用原图 CDN，避免把视频/封面链接错配。
        use_original = len(image_links) == len(resources) and bool(resources)
        entries = []
        for index, text in enumerate(resources):
            if use_original:
                width, height = self._markdown_image_size(text) if not text.startswith(("http://", "https://")) else (0, 0)
                entries.append((image_links[index], width, height))
                continue
            if text.startswith(("http://", "https://")):
                entries.append((text, 0, 0))
                continue
            try:
                retained = await asyncio.to_thread(self._retain, text)
                task = asyncio.create_task(self._cleanup_later())
                _CLEANUP_TASKS.add(task)
                task.add_done_callback(_CLEANUP_TASKS.discard)
                url = self._server_url(retained) or self._relay_url(retained)
                width, height = self._markdown_image_size(retained)
            except (OSError, ValueError, RuntimeError):
                url = ""
                width, height = 0, 0
            if url:
                entries.append((url, width, height))
        if not entries:
            return None
        # 图片统一使用约 96px 宽；整条 Markdown 只放一行，
        # 由 QQ 客户端按屏幕宽度自动换行显示。单图保留正常宽度。
        max_width = 400 if len(entries) == 1 else 96
        images = []
        for index, (url, width, height) in enumerate(entries, start=1):
            if width and height and width > max_width:
                height = max(1, round(height * max_width / width))
                width = max_width
            suffix = f" #{width}px #{height}px" if width and height else ""
            images.append(f"![图片{index}{suffix}]({url})")
        return {"type": "text", "msg": " ".join(images), "extra": {"forceMarkdown": True}}

    def _relay_url(self, retained):
        """媒体中转后备地址：只有启用且配置公网前缀时才生成。"""
        if not self._relay_enabled or not self._relay_base_url or retained is None:
            return ""
        return f"{self._relay_base_url}/{Path(retained).name}"

    def _server_url(self, retained):
        """把本机保留的媒体副本映射到公网访问地址。"""
        if not self._public_base_url or retained is None:
            return ""
        return f"{self._public_base_url}/astrbot/media/{Path(retained).name}"

    async def _send_markdown_video_links(self, links, covers=None, copy_links=False):
        """把视频压成一条 Markdown；copy_links=True 时封面不点击，另附可复制链接文本。"""
        covers = list(covers or [])
        if covers and len(covers) >= len(links):
            if copy_links:
                cover_items = [f"![视频{index + 1} #96px #128px]({covers[index]})" for index in range(len(links))]
                link_lines = [f"- 视频{index}：{url}" for index, url in enumerate(links, start=1)]
                msg = ("**视频封面：**\n" + " ".join(cover_items)
                       + "\n\n**视频链接（可复制）：**\n" + "\n".join(link_lines))
            else:
                items = []
                for index, url in enumerate(links):
                    cover = covers[index]
                    # 统一 96px 宽，所有封面放在同一行，由客户端自动换行；
                    # 标准 Markdown 的“图片作为链接”点击进入视频 URL。
                    items.append(f"[![视频{index + 1} #96px #128px]({cover})]({url})")
                msg = "**视频封面（点击封面播放）：**\n" + " ".join(items)
        else:
            lines = [f"- [视频{index}]({url})" for index, url in enumerate(links, start=1)]
            msg = "**视频链接：**\n" + "\n".join(lines)
        try:
            await self._sender.reply({"type": "text", "msg": msg, "extra": {"forceMarkdown": True}})
        except BaseException:
            pass

    async def _send_one_link_before_video(self, link):
        """服务器直链模式：每个视频发送前等待图片到达并发它自己的公网直链。"""
        if not link:
            return
        await asyncio.sleep(0.2)
        try:
            await self._sender.reply({"type": "text", "msg": f"下载直链：{link}"})
        except BaseException:
            pass
        await asyncio.sleep(0.2)

    async def _send_links_before_video(self, links):
        """按“图片回复-下载直链-视频”的顺序发送：先等图片发出，再发直链，再发视频。"""
        if not links or self._links_sent:
            return
        # 给上一张图片留出送达时间，避免文字直链抢在图片前面。
        await asyncio.sleep(0.2)
        try:
            await self._sender.reply({"type": "text", "msg": self._format_links(links)})
        except BaseException:
            pass
        finally:
            self._links_sent = True
        # 直链先落袋，再开始上传/发送视频。
        await asyncio.sleep(0.2)

    async def reply(self, payload, *args, **kwargs):
        if not isinstance(payload, dict) or payload.get("type") not in {"image", "video", "audio", "file"}:
            return await self._sender.reply(payload, *args, **kwargs)
        outgoing = dict(payload)
        path = outgoing.get("path") or ""
        local = bool(path) and not str(path).startswith(("https://", "http://"))
        if outgoing.get("type") == "video":
            # 多视频时每条都按同一条入站消息被动回复，避免被当作主动消息限量。
            msg_id = self._inbound_msg_id()
            if msg_id:
                outgoing.setdefault("msgId", msg_id)
        retained = None
        if local:
            retained = await asyncio.to_thread(self._retain, path)
            outgoing["path"] = str(retained)
            task = asyncio.create_task(self._cleanup_later())
            _CLEANUP_TASKS.add(task)
            task.add_done_callback(_CLEANUP_TASKS.discard)
        platform = str(self._sender.getFrom() or "") if hasattr(self._sender, "getFrom") else ""
        is_video = outgoing["type"] == "video"
        is_qq_video = is_video and local and platform in {"qqBot", "qq"}
        links = get_direct_links() if is_video else []
        link = links[self._video_index] if self._video_index < len(links) else (links[0] if links else "")
        server_url = self._server_url(retained) if is_video and local else ""
        is_server_video = bool(is_qq_video and server_url and self._video_mode in {"server_and_link", "server_only"})
        if is_qq_video and self._video_mode in {"markdown_links", "cover_copy_links"} and links:
            # 视频统一用一条 Markdown 聚合，单视频和多视频都适用。
            # 等最后一条视频到达后再发送，才能把所有本地副本的服务器地址一起列出。
            direct = links[self._video_index] if self._video_index < len(links) else (links[0] if links else "")
            platforms = get_video_platforms()
            video_platform = platforms[self._video_index] if self._video_index < len(platforms) else (platforms[0] if platforms else "")
            host_lower = (urlparse(direct).hostname or "").lower() if direct else ""
            chosen = direct
            if local and retained and direct and (video_platform == "tiktok" or "tiktok" in host_lower or "tikwm" in host_lower):
                server = self._server_url(retained)
                if server:
                    chosen = server
            while len(self._markdown_pending_links) <= self._video_index:
                self._markdown_pending_links.append("")
            self._markdown_pending_links[self._video_index] = chosen
            if self._video_index >= len(links) - 1 and not self._links_sent:
                chosen_links = [
                    self._markdown_pending_links[index] if index < len(self._markdown_pending_links) and self._markdown_pending_links[index] else link
                    for index, link in enumerate(links)
                ]
                await self._send_markdown_video_links(
                    chosen_links, get_video_cover_links(),
                    copy_links=self._video_mode == "cover_copy_links",
                )
                self._links_sent = True
            self._record({"media_type": "video", "video_mode": self._video_mode,
                          "skipped_video": True, "sent_markdown_links": True,
                          "direct_link_count": len(links)})
            self._video_index += 1
            return None
        if is_qq_video and self._video_mode == "link_only" and links:
            # 仅直链模式：不发送视频，只发下载直链（所有视频一次列出）。
            await self._send_links_before_video(links)
            try:
                Path(outgoing["path"]).unlink()
            except OSError:
                pass
            self._record({"media_type": "video", "video_mode": "link_only",
                          "skipped_video": True, "sent_link": True,
                          "direct_link_count": len(links)})
            self._video_index += 1
            return None
        # 没有直链时 link_only 回退到正常发送视频，避免丢内容。
        resource_kind = "local" if local else "url"
        if is_video and self._video_mode in {"url_and_link", "upload_and_link"}:
            await self._send_links_before_video(links)
        elif is_video and self._video_mode == "server_and_link":
            if is_server_video:
                await self._send_one_link_before_video(server_url)
            else:
                # 未配置公网地址时回退到本机上传，并尽量保留原始下载直链。
                await self._send_links_before_video(links)
        if is_server_video:
            # 服务器直链模式：本机缓存文件通过公网地址交给 QQ 平台下载，平台失败用本地副本回退。
            outgoing["path"] = server_url
            extra = dict(outgoing.get("extra") or {})
            extra["fallbackPath"] = str(retained)
            outgoing["extra"] = extra
            resource_kind = "server_url"
        elif is_qq_video and self._video_mode in {"url_and_link", "url_only"} and link:
            # 原始 CDN 直链模式：媒体路径直接交给 QQ 平台下载转存，本机不再上传视频字节。
            # 本地保留的副本作为平台下载失败时的最终回退；若启用了媒体中转，
            # 先让适配器尝试公网中转后备，再回退本机分片上传。
            outgoing["path"] = link
            extra = dict(outgoing.get("extra") or {})
            relay_url = self._relay_url(retained)
            if relay_url:
                extra["fallbackUrl"] = relay_url
            extra["fallbackPath"] = str(retained)
            outgoing["extra"] = extra
            resource_kind = "url"
        summary = {"media_type": outgoing["type"], "video_mode": self._video_mode,
                   "resource_kind": resource_kind,
                   "delivery": {"server_url": "server_url", "url": "remote_url"}.get(resource_kind, "local"),
                   "private_copy_retained": local, "retention_seconds": self._retention if local else 0,
                   "direct_link_count": len(links),
                   "relay_fallback_configured": bool(is_qq_video and self._relay_url(retained)),
                   "native_reply_returned": False, "receipt_available": False,
                   "sent_bytes": retained.stat().st_size if resource_kind == "local" and local else None}
        try:
            receipt = await self._sender.reply(outgoing, *args, **kwargs)
            summary["native_reply_returned"] = True
            summary["result_type"] = type(receipt).__name__
            summary["explicit_failure"] = receipt is False
            summary["receipt_available"] = (
                bool(receipt) if isinstance(receipt, str) else
                bool(receipt.get("message_id") or receipt.get("msgId") or receipt.get("id"))
                if isinstance(receipt, dict) else False)
            if is_video:
                self._video_index += 1
            return receipt
        except BaseException as error:
            summary["exception_type"] = type(error).__name__
            raise
        finally:
            try:
                self._record(summary)
            except OSError:
                # 回执诊断失败不更改原生发送的实际结果。
                pass
