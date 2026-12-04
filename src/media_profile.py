"""媒体解析插件的外围配置约束，不修改原插件源码或配置文件。"""

import copy
import json
from pathlib import Path


def media_parser_config(name: str, config: dict, data_root: Path) -> dict:
    """强制使用专属缓存，并关闭未实现的宿主专有能力。"""
    if name != "astrbot_plugin_media_parser":
        raise ValueError("当前仅验证媒体解析插件")
    result = copy.deepcopy(config)
    cache = Path(data_root).resolve() / "plugin_data" / name / "cache"
    result.setdefault("download", {})["cache_dir"] = str(cache)
    result.setdefault("media_relay", {})["enable"] = False
    translation = result.setdefault("translation", {})
    translation["summary_categories"] = []
    translation["enable"] = False
    # 文字转图复用原版Pillow渲染与已校验字体，不依赖外部浏览器。
    # 仍不允许通过配置启动未适配的浏览器或其他外部进程。
    message = result.setdefault("message", {})
    message.setdefault("reaction", {})["enable"] = False
    # BNCR 新增“Markdown 多图一条”发送方式：只在该模式启用时改变图片输出，
    # 不影响原来的文本卡/视频路径。多图一条要求原插件按相邻图片成组，且不把图集
    # 嵌进分享卡；本模式强制关闭文字显式渲染，改由兼容层把图片拼成一条 Markdown。
    try:
        settings_path = Path(data_root).resolve().parent / "settings.json"
        bridge_settings = json.loads(settings_path.read_text(encoding="utf-8")) if settings_path.is_file() else {}
    except (OSError, ValueError):
        bridge_settings = {}
    if isinstance(bridge_settings, dict) and bridge_settings.get("image_mode") == "markdown_album":
        media = message.setdefault("media_display", {})
        media["image_send_mode"] = "多图一条"
        # 不关闭文字转图，避免改变现有文本/视频路径；只关闭分享卡内嵌图集，
        # 让图片节点回到独立发送队列，再由兼容层合成一条 Markdown 多图。
        text = message.setdefault("text_metadata", {})
        text["share_cover"] = False
    bilibili = result.setdefault("bilibili_enhanced", {})
    bilibili.setdefault("admin_assist", {})["enable"] = False
    return result
