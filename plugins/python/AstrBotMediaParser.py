r"""
# @author T-rabbit
# @name AstrBotMediaParser
# @team T-rabbit
# @version 1.0.0
# @rule (?:https?://[^\s]+|^AstrBot兼容状态$|^\[(?:卡片消息|QQ小程序)\]|^\[CQ:json|^\s*\{[\s\S]*"(?:meta|ark_data)")
# @description 在 BNCR 的 Bncr2python 运行时中兼容 AstrBot 媒体解析插件：解析分享链接并通过当前聊天平台发送媒体。
# @admin False
# @disable False
# @classification ["媒体解析"]
# @service False
# @priority 10
# @public true
"""

import asyncio
import logging
import os
from pathlib import Path
import sys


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
logger = logging.getLogger("bncr.astrbot.entry")
RUNTIME_VERSION = 12


def _relay_media_base(value):
    """把媒体中转回调根地址规范成公网媒体路由前缀。"""
    text = str(value or "").strip().rstrip("/")
    if not text.startswith(("http://", "https://")):
        return ""
    if text.endswith("/astrbot"):
        return text + "/media"
    return text + "/astrbot/media"


def _record_framework_load():
    """仅在 BNCR 注入框架符号时记录进程身份，不作为消息送达证据。"""
    try:
        runtime = sysMethod  # 由 Bncr2python 在加载普通插件时注入。
    except NameError:
        return
    if runtime is None:
        return
    import json
    import tempfile
    from runtime_scope import plugin_scope
    with plugin_scope(BASE):
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", delete=False) as stream:
            json.dump({"pid": os.getpid(), "module": __name__,
                       "framework_symbol_injected": True}, stream, ensure_ascii=False)
            temporary = stream.name
        os.replace(temporary, BASE / "framework-load.json")


async def main(sender):
    """默认不启用；开关开启后白名单平台的所有用户都可触发媒体解析。"""
    global _host
    try:
        _ensure_support()
        _ensure_dependencies()
        _ensure_default_settings()
        _record_framework_load()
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

        # 只由真正处理到管理员消息的进程写入，不把启动尝试误当成接管成功。
        with plugin_scope(BASE):
            import tempfile
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=BASE, delete=False) as stream:
                json.dump({"pid": os.getpid(), "runtime_version": RUNTIME_VERSION,
                           "config_reload": "next_message"}, stream)
                runtime_status = stream.name
            os.replace(runtime_status, BASE / "runtime-status.json")

        settings_path = BASE / "settings.json"
        settings = json.loads(settings_path.read_text()) if settings_path.is_file() else {}
        if not isinstance(settings, dict):
            raise ValueError("设置必须是 JSON 对象")
        if sender.getMsg().strip() == "AstrBot兼容状态":
            if not await sender.isAdmin():
                return "next"
            enabled = settings.get("enabled") is True
            config_path = BASE / "data/config/astrbot_plugin_media_parser_config.json"
            saved_config = json.loads(config_path.read_text()) if config_path.is_file() else {}
            rendering = saved_config.get("message", {}).get("text_metadata", {}).get("render_to_image", False) is True
            await sender.reply(f"AstrBot兼容层：{'开启' if enabled else '关闭'}；"
                               f"运行版本：{RUNTIME_VERSION}；已保存文字转图：{'开启' if rendering else '关闭'}；"
                               "配置将在下一条链接处理前重新读取。图片/视频实际送达仍以平台显示为准。")
            return "next"
        if settings.get("enabled") is not True:
            return "next"
        platforms = settings.get("platforms", [])
        if not isinstance(platforms, list):
            raise ValueError("平台白名单必须是列表")
        if platforms and str(sender.getFrom()) not in platforms:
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
                loaded = json.loads(plugin_config_path.read_text())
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
        # 不能把远程正文、Cookie 或配置原值打印进日志。
        if logger.handlers:
            logger.error("AstrBot兼容处理失败，异常类型：%s", type(failure).__name__)
        await sender.reply("插件处理未完成，请检查专属运行日志；本次没有确认媒体送达。")
    return "next"
