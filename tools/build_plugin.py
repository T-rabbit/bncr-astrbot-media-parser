#!/usr/bin/env python3
"""Build the single-file BNCR marketplace plugin from the source tree.

The BNCR plugin market indexes one file per plugin and installs only that file.
Therefore plugins/python/AstrBotMediaParser.py embeds a compressed support
bundle containing the compatibility package and the pinned upstream plugin.
Each build computes a deterministic SHA-256 digest so marketplace updates
always overwrite stale extracted support files while preserving user config/data.
"""
from __future__ import annotations

import base64
import hashlib
import io
import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
WEB = ROOT / "web"
UPSTREAM = ROOT / "upstream" / "astrbot_plugin_media_parser"
OUT = ROOT / "plugins" / "python" / "AstrBotMediaParser.py"
PLUGIN_VERSION = "1.1.0"
FIXED_ZIP_TIME = (2026, 1, 1, 0, 0, 0)

EXCLUDE_UPSTREAM_NAMES = {
    ".git", "__pycache__", "docs", "logo.png", "CHANGELOG.md",
    "README.md", "AGENTS.md", "run_local.py",
}


def collect_support_files() -> list[tuple[Path, Path]]:
    files: list[tuple[Path, Path]] = []
    for path in sorted(SRC.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        if path.suffix not in {".py"}:
            continue
        if path.name == "astrbot_compat.py":
            continue
        files.append((path, Path("lib") / path.relative_to(SRC)))
    for path in sorted(UPSTREAM.rglob("*")):
        if not path.is_file():
            continue
        if any(part in EXCLUDE_UPSTREAM_NAMES for part in path.parts):
            continue
        files.append((path, Path("plugins/astrbot_plugin_media_parser") / path.relative_to(UPSTREAM)))
    for path in sorted(WEB.glob("*")):
        if path.is_file():
            files.append((path, Path("web") / path.name))
    # Companion Node config plugins are kept as optional source files; the main
    # Python plugin does not auto-install them.
    for name in ("astrbot-config-access.js", "astrbot-config-web.js"):
        path = SRC / name
        if path.is_file():
            files.append((path, Path("companion") / name))
    files.sort(key=lambda pair: pair[1].as_posix())
    return files


def make_bundle() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for source, target in collect_support_files():
            info = zipfile.ZipInfo(filename=target.as_posix(), date_time=FIXED_ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o600 << 16
            archive.writestr(info, source.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    return buffer.getvalue()


def wrapped_base64(encoded: bytes) -> str:
    text = encoded.decode("ascii")
    width = 120
    lines = [text[i:i + width] for i in range(0, len(text), width)]
    return "(\n" + "\n".join(f'    "{line}"' for line in lines) + "\n)"


def build() -> Path:
    source = (SRC / "astrbot_compat.py").read_text(encoding="utf-8")
    old_header = source[source.index('r"""'):source.index('"""', source.index('r"""') + 4) + 3]
    new_header = f'''r"""
# @author T-rabbit
# @name AstrBotMediaParser
# @team T-rabbit
# @version {PLUGIN_VERSION}
# @rule (?:https?://[^\\s]+|^AstrBot兼容状态$|^\\[(?:卡片消息|QQ小程序)\\]|^\\[CQ:json|^\\s*\\{{[\\s\\S]*"(?:meta|ark_data)")
# @description 在 BNCR 的 Bncr2python 运行时中兼容 AstrBot 媒体解析插件：解析分享链接并通过当前聊天平台发送媒体。
# @admin False
# @disable False
# @classification ["媒体解析"]
# @service False
# @priority 10
# @public true
"""'''
    source = source.replace(old_header, new_header, 1)

    bundle_bytes = make_bundle()
    bundle_digest = hashlib.sha256(bundle_bytes).hexdigest()[:12]
    support_version = f"{PLUGIN_VERSION}-{bundle_digest}"
    bundle_b64 = base64.b64encode(bundle_bytes)
    helper = f'''import threading as _threading
SUPPORT_VERSION = {support_version!r}
SUPPORT_B64 = {wrapped_base64(bundle_b64)}
_BOOTSTRAP_LOCK = _threading.Lock()
_bootstrapped_key = None
_deps_checked = False


def _ensure_support():
    """首次运行或支持包哈希变化时，原子更新兼容库与固定版本上游插件（保留用户配置与数据）。"""
    marker = BASE / ".astrbot_support_version"
    lib = BASE / "lib" / "compat_host.py"
    upstream = BASE / "plugins" / "astrbot_plugin_media_parser" / "main.py"
    if marker.is_file() and lib.is_file() and upstream.is_file():
        try:
            if marker.read_text(encoding="utf-8").strip() == SUPPORT_VERSION:
                return False
        except OSError:
            pass
    import base64
    import importlib
    import io
    import tempfile
    import zipfile
    BASE.mkdir(parents=True, exist_ok=True, mode=0o700)
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(SUPPORT_B64))) as archive:
        for member in archive.infolist():
            rel = Path(member.filename)
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError("支持包路径非法")
            dest = (BASE / rel).resolve()
            if not dest.is_relative_to(BASE):
                raise ValueError("支持包解压目标越界")
            dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            data = archive.read(member)
            with tempfile.NamedTemporaryFile(mode="wb", dir=dest.parent, delete=False) as tmp:
                tmp.write(data)
                tmp_name = tmp.name
            os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, dest)
    for mod_name in list(sys.modules):
        if mod_name in {{"compat_host", "outgoing_media", "media_links", "media_profile", "card_messages", "runtime_scope", "tool_processes"}} or mod_name.startswith("astrbot.") or mod_name == "astrbot":
            sys.modules.pop(mod_name, None)
    importlib.invalidate_caches()
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=BASE, delete=False) as tmp:
        tmp.write(SUPPORT_VERSION + "\\n")
        marker_tmp = tmp.name
    os.chmod(marker_tmp, 0o600)
    os.replace(marker_tmp, marker)
    return True


def _ensure_dependencies():
    """仅在进程内检查一次运行依赖；缺失时尝试自动安装。"""
    global _deps_checked
    if _deps_checked:
        return
    missing = []
    for module, package in (("aiohttp", "aiohttp>=3.9"),
                            ("PIL", "pillow>=10"),
                            ("cryptography", "cryptography>=43")):
        try:
            __import__(module)
        except Exception:
            missing.append(package)
    if not missing:
        _deps_checked = True
        return
    runtime = globals().get("sysMethod")
    install = getattr(runtime, "pipInstall", None) if runtime is not None else None
    if callable(install):
        try:
            install(missing)
            _deps_checked = True
        except Exception:
            pass


def _ensure_default_settings():
    """首次运行写一份可用的默认配置；已有用户配置绝不覆盖。"""
    path = BASE / "settings.json"
    if path.exists():
        return
    import json
    import tempfile
    BASE.mkdir(parents=True, exist_ok=True, mode=0o700)
    content = json.dumps({{
        "enabled": True,
        "platforms": ["qq", "qqBot", "pgm"],
        "self_id": "",
        "video_mode": "markdown_links",
        "image_mode": "markdown_album",
        "public_base_url": "",
    }}, ensure_ascii=False, indent=2) + "\\n"
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=BASE, delete=False) as tmp:
        tmp.write(content)
        tmp_name = tmp.name
    os.chmod(tmp_name, 0o600)
    if not path.exists():
        os.replace(tmp_name, path)
    else:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass


def _bootstrap_once():
    """并发安全地完成支持包解压/升级、依赖检查与默认配置初始化。"""
    global _bootstrapped_key, _host
    target_key = (str(BASE), SUPPORT_VERSION)
    marker = BASE / ".astrbot_support_version"
    if _bootstrapped_key == target_key and marker.is_file():
        return
    with _BOOTSTRAP_LOCK:
        if _bootstrapped_key == target_key and marker.is_file():
            return
        upgraded = _ensure_support()
        if upgraded:
            _host = None
        _ensure_dependencies()
        _ensure_default_settings()
        _bootstrapped_key = target_key


'''
    source = re.sub(r"RUNTIME_VERSION = \d+\n", lambda _match: _match.group(0) + helper, source, count=1)
    # The original entry invokes this at import time, before the support bundle
    # has been extracted. Move it into main() after bootstrap.
    source = source.replace("_record_framework_load()\n\n\nasync def main", "async def main", 1)
    source = source.replace(
        "    try:\n        import json\n",
        "    try:\n        _bootstrap_once()\n        _record_framework_load()\n        import json\n",
        1,
    )
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(source, encoding="utf-8")
    return OUT


if __name__ == "__main__":
    output = build()
    print(output)
    print(f"bytes={output.stat().st_size}")
