#!/usr/bin/env python3
"""Build the single-file BNCR marketplace plugin from the source tree.

The BNCR plugin market indexes one file per plugin and installs only that file.
Therefore plugins/python/AstrBotMediaParser.py embeds a compressed support
bundle containing the compatibility package and the pinned upstream plugin.
"""
from __future__ import annotations

import base64
import io
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
WEB = ROOT / "web"
UPSTREAM = ROOT / "upstream" / "astrbot_plugin_media_parser"
OUT = ROOT / "plugins" / "python" / "AstrBotMediaParser.py"
BUNDLE_VERSION = "1.0.0"

EXCLUDE_UPSTREAM_NAMES = {
    ".git", "__pycache__", "docs", "logo.png", "CHANGELOG.md",
    "README.md", "AGENTS.md", "run_local.py",
}


def collect_support_files() -> list[tuple[Path, Path]]:
    files: list[tuple[Path, Path]] = []
    for path in SRC.rglob("*"):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        if path.suffix not in {".py"}:
            continue
        if path.name == "astrbot_compat.py":
            continue
        files.append((path, Path("lib") / path.relative_to(SRC)))
    for path in UPSTREAM.rglob("*"):
        if not path.is_file():
            continue
        if any(part in EXCLUDE_UPSTREAM_NAMES for part in path.parts):
            continue
        files.append((path, Path("plugins/astrbot_plugin_media_parser") / path.relative_to(UPSTREAM)))
    for path in WEB.glob("*"):
        if path.is_file():
            files.append((path, Path("web") / path.name))
    # Companion Node config plugins are kept as optional source files; the main
    # Python plugin does not auto-install them.
    for name in ("astrbot-config-access.js", "astrbot-config-web.js"):
        path = SRC / name
        if path.is_file():
            files.append((path, Path("companion") / name))
    return files


def make_bundle() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for source, target in collect_support_files():
            archive.write(source, target.as_posix())
    return buffer.getvalue()


def wrapped_base64(encoded: bytes) -> str:
    text = encoded.decode("ascii")
    width = 120
    lines = [text[i:i + width] for i in range(0, len(text), width)]
    return "(\n" + "\n".join(f'    "{line}"' for line in lines) + "\n)"


def build() -> Path:
    source = (SRC / "astrbot_compat.py").read_text(encoding="utf-8")
    old_header = source[source.index('r"""'):source.index('"""', source.index('r"""') + 4) + 3]
    new_header = '''r"""
# @author T-rabbit
# @name AstrBotMediaParser
# @team T-rabbit
# @version 1.0.0
# @rule (?:https?://[^\\s]+|^AstrBot兼容状态$|^\\[(?:卡片消息|QQ小程序)\\]|^\\[CQ:json|^\\s*\\{[\\s\\S]*"(?:meta|ark_data)")
# @description 在 BNCR 的 Bncr2python 运行时中兼容 AstrBot 媒体解析插件：解析分享链接并通过当前聊天平台发送媒体。
# @admin False
# @disable False
# @classification ["媒体解析"]
# @service False
# @priority 10
# @public true
"""'''
    source = source.replace(old_header, new_header, 1)

    bundle_b64 = base64.b64encode(make_bundle())
    helper = f'''SUPPORT_VERSION = {BUNDLE_VERSION!r}
SUPPORT_B64 = {wrapped_base64(bundle_b64)}


def _ensure_support():
    """首次运行从单文件插件中解出兼容库与固定版本上游插件。"""
    marker = BASE / ".astrbot_support_version"
    lib = BASE / "lib" / "compat_host.py"
    upstream = BASE / "plugins" / "astrbot_plugin_media_parser" / "main.py"
    if marker.is_file() and lib.is_file() and upstream.is_file():
        try:
            if marker.read_text(encoding="utf-8").strip() == SUPPORT_VERSION:
                return
        except OSError:
            pass
    import base64
    import io
    import zipfile
    BASE.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(SUPPORT_B64))) as archive:
        archive.extractall(BASE)
    import importlib
    importlib.invalidate_caches()
    marker.write_text(SUPPORT_VERSION + "\\n", encoding="utf-8")


def _ensure_dependencies():
    """尽量自动安装运行所需的纯运行依赖；失败时由后续导入给出明确错误。"""
    missing = []
    for module, package in (("aiohttp", "aiohttp>=3.9"),
                            ("PIL", "pillow>=10"),
                            ("cryptography", "cryptography>=43")):
        try:
            __import__(module)
        except Exception:
            missing.append(package)
    if not missing:
        return
    runtime = globals().get("sysMethod")
    install = getattr(runtime, "pipInstall", None) if runtime is not None else None
    if callable(install):
        try:
            install(missing)
        except Exception:
            pass


def _ensure_default_settings():
    """首次运行写一份可用的默认配置；已有用户配置绝不覆盖。"""
    path = BASE / "settings.json"
    if path.exists():
        return
    import json
    BASE.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({{
        "enabled": True,
        "platforms": ["qq", "qqBot", "pgm"],
        "self_id": "",
        "video_mode": "markdown_links",
        "image_mode": "markdown_album",
        "public_base_url": "",
    }}, ensure_ascii=False, indent=2) + "\\n", encoding="utf-8")


'''
    import re
    source = re.sub(r"RUNTIME_VERSION = \d+\n", lambda _match: _match.group(0) + helper, source, count=1)
    # The original entry invokes this at import time, before the support bundle
    # has been extracted. Move it into main() after bootstrap.
    source = source.replace("_record_framework_load()\n\n\nasync def main", "async def main", 1)
    source = source.replace(
        "    try:\n        import json\n",
        "    try:\n        _ensure_support()\n        _ensure_dependencies()\n        _ensure_default_settings()\n        _record_framework_load()\n        import json\n",
        1,
    )
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(source, encoding="utf-8")
    return OUT


if __name__ == "__main__":
    output = build()
    print(output)
    print(f"bytes={output.stat().st_size}")
