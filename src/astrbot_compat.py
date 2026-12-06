r"""
# @author local
# @name astrbot_compat
# @team local
# @version 0.2.0
# @rule (?:https?://[^\s]+|^AstrBot兼容状态$|^\[(?:卡片消息|QQ小程序)\]|^\[CQ:json|^\s*\{[\s\S]*"(?:meta|ark_data)")
# @description AstrBot 插件受限兼容宿主
# @admin False
# @disable False
# @classification ["Service"]
# @service False
# @priority 10
"""

import asyncio
import logging
import os
from pathlib import Path
import re
import sys
import traceback


# 兼容包与第三方插件必须在加载器扫描目录以外，避免逐文件重复加载。
BASE = Path(os.environ.get("BNCR_ASTRBOT_HOME", "/bncr/BncrData/astrbot-plugins")).resolve()
LIB = BASE / "lib"
if str(LIB) not in sys.path:
    sys.path.insert(0, str(LIB))
DEPS = BASE / "deps"
if str(DEPS) not in sys.path:
    sys.path.insert(1, str(DEPS))

_host = None
_lock = asyncio.Lock()
_framework_recorded_pid = None
_runtime_status_key = None
logger = logging.getLogger("bncr.astrbot.entry")
RUNTIME_VERSION = 14


_MEDIA_TRIGGER_RE = re.compile(
    r'(?:https?://[^\s]+|\[(?:卡片消息|QQ小程序)\]|\[CQ:json|\{[\s\S]*"(?:meta|ark_data)")'
)


def _should_skip_qqbot_quote(sender):
    """qqBot 引用/回复消息若链接或卡片仅来自被引用内容，则必须包含“解析”关键词才触发。"""
    if str(sender.getFrom() or "") != "qqBot":
        return False
    msg_info = getattr(sender, "msgInfo", None)
    if not isinstance(msg_info, dict) or "rawMsg" not in msg_info:
        return False
    raw_msg = str(msg_info.get("rawMsg") or "").strip()
    full_msg = str(sender.getMsg() or "").strip()
    if not _MEDIA_TRIGGER_RE.search(full_msg):
        return False
    if _MEDIA_TRIGGER_RE.search(raw_msg):
        return False
    return "解析" not in raw_msg


def _relay_media_base(value):
    """把媒体中转回调根地址规范成公网媒体路由前缀。"""
    text = str(value or "").strip().rstrip("/")
    if not text.startswith(("http://", "https://")):
        return ""
    if text.endswith("/astrbot"):
        return text + "/media"
    return text + "/astrbot/media"


def _safe_failure_location(failure):
    """提取不含消息正文与凭据的异常栈位置（文件名:行号:函数名）。"""
    tb = getattr(failure, "__traceback__", None)
    if tb is None:
        return "unknown"
    frames = traceback.extract_tb(tb)
    if not frames:
        return "unknown"
    chosen = frames[-1]
    base_str = str(BASE)
    for frame in reversed(frames):
        filename = str(frame.filename or "")
        if filename.startswith(base_str) or filename == __file__:
            chosen = frame
            break
    name = Path(chosen.filename or "unknown").name
    func = re.sub(r"[^A-Za-z0-9_<>.]", "", str(chosen.name or ""))
    return f"{name}:{chosen.lineno}:{func}"


def _record_framework_load():
    """仅在 BNCR 注入框架符号时记录进程身份，同进程不重复写盘。"""
    global _framework_recorded_pid
    try:
        runtime = sysMethod  # 由 Bncr2python 在加载普通插件时注入。
    except NameError:
        return
    if runtime is None:
        return
    pid = os.getpid()
    target = BASE / "framework-load.json"
    if _framework_recorded_pid == pid and target.is_file():
        return
    import json
    import tempfile
    from runtime_scope import plugin_scope
    with plugin_scope(BASE):
        BASE.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=BASE, delete=False) as stream:
            json.dump({"pid": pid, "module": __name__,
                       "framework_symbol_injected": True}, stream, ensure_ascii=False)
            temporary = stream.name
        os.replace(temporary, target)
    _framework_recorded_pid = pid


def _ensure_runtime_status():
    """只由真正处理消息的进程写入状态文件，同进程同版本不重复落盘。"""
    global _runtime_status_key
    key = (os.getpid(), RUNTIME_VERSION)
    target = BASE / "runtime-status.json"
    if _runtime_status_key == key and target.is_file():
        return
    import json
    import tempfile
    from runtime_scope import plugin_scope
    with plugin_scope(BASE):
        BASE.mkdir(parents=True, exist_ok=True, mode=0o700)
        payload = {
            "pid": os.getpid(),
            "runtime_version": RUNTIME_VERSION,
            "config_reload": "next_message",
        }
        support_ver = globals().get("SUPPORT_VERSION")
        if isinstance(support_ver, str) and support_ver:
            payload["support_version"] = support_ver
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=BASE, delete=False) as stream:
            json.dump(payload, stream, ensure_ascii=False)
            runtime_status = stream.name
        os.replace(runtime_status, target)
    _runtime_status_key = key


_record_framework_load()


async def main(sender):
    """默认不启用；开关开启后白名单平台的所有用户都可触发媒体解析。"""
    global _host
    try:
        import json
        from compat_host import PluginHost
        from media_profile import media_parser_config
        from runtime_scope import plugin_scope
        from outgoing_media import OutboxSender
        from tool_processes import install_tool_bridge
        from card_messages import prepare_card_sender
        install_tool_bridge()

        # 日志仅写入专属目录；不向共享进程的 root logger 传播。
        with plugin_scope(BASE):
            from logging.handlers import RotatingFileHandler
            log_dir = BASE / "logs"
            log_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            for name in ("astrbot.bncr", "bncr.astrbot.entry", "bncr.astrbot.host"):
                target_logger = logging.getLogger(name)
                if not target_logger.handlers:
                    handler = RotatingFileHandler(log_dir / "runtime.log", maxBytes=1048576,
                                                  backupCount=2, encoding="utf-8")
                    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
                    target_logger.addHandler(handler)
                    target_logger.setLevel(logging.WARNING)
                target_logger.propagate = False

        _ensure_runtime_status()

        settings_path = BASE / "settings.json"
        settings = json.loads(settings_path.read_text(encoding="utf-8")) if settings_path.is_file() else {}
        if not isinstance(settings, dict):
            raise ValueError("设置必须是 JSON 对象")
        if sender.getMsg().strip() == "AstrBot兼容状态":
            if not await sender.isAdmin():
                return "next"
            enabled = settings.get("enabled") is True
            config_path = BASE / "data/config/astrbot_plugin_media_parser_config.json"
            saved_config = json.loads(config_path.read_text(encoding="utf-8")) if config_path.is_file() else {}
            rendering = saved_config.get("message", {}).get("text_metadata", {}).get("render_to_image", False) is True
            video_mode = str(settings.get("video_mode") or "url_and_link")
            image_mode = str(settings.get("image_mode") or "original")
            has_public = bool(str(settings.get("public_base_url") or "").strip())
            support_ver = globals().get("SUPPORT_VERSION") or ""
            extra_parts = [
                f"视频模式：{video_mode}",
                f"图片模式：{image_mode}",
                f"公网副本：{'已配置' if has_public else '未配置'}",
            ]
            if support_ver:
                extra_parts.append(f"支持包：{support_ver}")
            await sender.reply(
                f"AstrBot兼容层：{'开启' if enabled else '关闭'}；"
                f"运行版本：{RUNTIME_VERSION}；已保存文字转图：{'开启' if rendering else '关闭'}；"
                + "；".join(extra_parts)
                + "；配置将在下一条链接处理前重新读取。图片/视频实际送达仍以平台显示为准。"
            )
            return "next"
        if settings.get("enabled") is not True:
            return "next"
        platforms = settings.get("platforms", [])
        if not isinstance(platforms, list):
            raise ValueError("平台白名单必须是列表")
        if platforms and str(sender.getFrom()) not in platforms:
            return "next"
        if _should_skip_qqbot_quote(sender):
            return "next"
        async with _lock:
            if _host is None:
                _host = PluginHost(BASE / "plugins", BASE / "data",
                                   self_id=str(settings.get("self_id", "")),
                                   runtime_root=BASE, config_transform=media_parser_config,
                                   message_preprocessor=prepare_card_sender)
        video_mode = str(settings.get("video_mode") or "url_and_link")
        image_mode = str(settings.get("image_mode") or "original")
        public_base_url = str(settings.get("public_base_url") or "")
        relay_config = {}
        try:
            plugin_config_path = BASE / "data/config/astrbot_plugin_media_parser_config.json"
            if plugin_config_path.is_file():
                loaded = json.loads(plugin_config_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and isinstance(loaded.get("media_relay"), dict):
                    relay_config = loaded["media_relay"]
        except (OSError, ValueError):
            relay_config = {}
        relay_enabled = relay_config.get("enable") is True
        relay_callback = str(relay_config.get("callback_url") or "").strip()
        if not relay_callback:
            relay_callback = public_base_url
        try:
            relay_ttl = max(30, int(relay_config.get("ttl") or 300))
        except (TypeError, ValueError):
            relay_ttl = 300
        relay_base_url = _relay_media_base(relay_callback) if relay_enabled else ""
        await _host.dispatch("astrbot_plugin_media_parser",
                             OutboxSender(sender, BASE, video_mode=video_mode,
                                          image_mode=image_mode,
                                          public_base_url=public_base_url,
                                          relay_enabled=relay_enabled,
                                          relay_base_url=relay_base_url,
                                          relay_ttl=relay_ttl))
    except asyncio.CancelledError:
        raise
    except Exception as failure:
        # 不能把远程正文、Cookie 或配置原值打印进日志，仅记录异常类型与代码栈位置。
        if logger.handlers:
            logger.error("AstrBot兼容处理失败，异常类型：%s，位置：%s",
                         type(failure).__name__, _safe_failure_location(failure))
        await sender.reply("插件处理未完成，请检查专属运行日志；本次没有确认媒体送达。")
    return "next"
