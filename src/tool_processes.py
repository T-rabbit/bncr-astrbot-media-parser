"""仅为已校验的私有ffmpeg提供本地媒体处理，不放开任意外部进程。"""

import asyncio
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys

from runtime_scope import current_plugin_root, _verified_process

_STATE = "_bncr_tool_process_bridge"
_FLAGS = {"-y", "-n", "-nostdin", "-hide_banner", "-an", "-vn", "-shortest", "-xerror",
          "-show_format", "-show_streams"}
_VALUES = {"-loglevel", "-v", "-i", "-map", "-c", "-c:v", "-c:a", "-movflags",
           "-frames:v", "-update", "-fs", "-t", "-f", "-max_pixels", "-decryption_key",
           "-protocol_whitelist", "-of", "-show_entries"}


def _local(value, root, *, must_exist=False):
    """只允许专属目录内的绝对本地文件；网络取流由Python下载器完成。"""
    if not isinstance(value, str) or not value or "\x00" in value or "://" in value:
        raise PermissionError("受控媒体工具仅接受本地文件")
    path = Path(value)
    if not path.is_absolute() or not path.resolve().is_relative_to(root):
        raise PermissionError("媒体工具路径越界")
    if must_exist and not path.is_file():
        raise FileNotFoundError("媒体输入不存在")
    return str(path.resolve())


def tool_definition(root, name):
    """每次执行重新核验启动清单与工具摘要，拒绝被替换的可执行文件。"""
    root = Path(root).resolve()
    manifest = root / "tools/ffmpeg/launch.json"
    if not manifest.exists():
        raise FileNotFoundError("私有ffmpeg尚未准备完成")
    if manifest.is_symlink() or not manifest.resolve().is_relative_to(root):
        raise PermissionError("媒体工具清单越界")
    data = json.loads(manifest.read_text())
    definition = data["tools"][name]
    argv = definition["argv"]
    hashes = definition["sha256"]
    if not isinstance(argv, list) or not argv or any(not isinstance(x, str) for x in argv):
        raise ValueError("媒体工具启动清单无效")
    executable = Path(argv[0]).resolve()
    if not executable.is_relative_to(root) and argv[0] != "/lib/ld-musl-x86_64.so.1":
        raise PermissionError("只允许私有工具或系统musl加载器")
    for filename, expected in hashes.items():
        p = Path(filename)
        if not p.resolve().is_relative_to(root):
            raise PermissionError("工具摘要目标越界")
        if hashlib.sha256(p.read_bytes()).hexdigest() != expected:
            raise PermissionError("媒体工具摘要不匹配")
    if not hashes:
        raise ValueError("媒体工具缺少完整性校验")
    return argv


def _arguments(name, arguments, root):
    """白名单覆盖原版的本地转封装、解密与单帧转换，不接受任意滤镜。"""
    result = []
    outputs = 0
    index = 0
    while index < len(arguments):
        value = str(arguments[index])
        if value in _FLAGS:
            result.append(value)
        elif value in _VALUES:
            if index + 1 == len(arguments):
                raise ValueError("媒体工具参数缺少值")
            index += 1
            setting = str(arguments[index])
            if value == "-i":
                setting = _local(setting, root, must_exist=True)
            elif value in {"-c", "-c:v", "-c:a"} and setting not in {"copy", "png", "aac", "libopus", "pcm_s16le"}:
                raise PermissionError("尚未验证此媒体编码器")
            elif value in {"-loglevel", "-v"} and setting not in {"quiet", "error", "warning"}:
                raise PermissionError("无效日志等级")
            elif value == "-map" and not re.fullmatch(r"[0-9]+:[av](?::[0-9]+)?\??", setting):
                raise PermissionError("无效媒体流映射")
            elif value == "-movflags" and setting != "+faststart":
                raise PermissionError("无效封装标记")
            elif value == "-protocol_whitelist" and set(setting.split(",")) - {"file", "pipe"}:
                raise PermissionError("尚未开放媒体工具网络协议")
            elif value == "-decryption_key" and not re.fullmatch(r"[0-9a-fA-F]{32}", setting):
                raise PermissionError("无效媒体解密参数")
            elif value == "-f" and setting not in {"null", "mp4", "image2", "wav", "ogg"}:
                raise PermissionError("无效输出格式")
            elif value == "-of" and setting != "json":
                raise PermissionError("探测输出必须为JSON")
            elif value == "-show_entries" and not re.fullmatch(r"[A-Za-z0-9_,:=]+", setting):
                raise PermissionError("探测字段无效")
            elif value in {"-frames:v", "-update", "-fs", "-t", "-max_pixels"}:
                if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", setting) or float(setting) > 1024 * 1024 * 1024:
                    raise PermissionError("媒体工具数值参数无效")
            result.extend((value, setting))
        elif value.startswith("-") and value != "-":
            raise PermissionError("未验证的媒体工具参数")
        else:
            result.append("-" if value == "-" else _local(value, root, must_exist=name == "ffprobe"))
            outputs += 1
        index += 1
    if name == "ffmpeg" and not outputs:
        raise PermissionError("媒体工具必须有明确的本地输出")
    return result


_CURL_FIXED_FLAGS = {"-L", "-sS", "--compressed"}
_CURL_VALUE_FLAGS = {"--connect-timeout", "--max-time", "-A", "-H", "-x", "-w"}
_TIKTOK_HOSTS = {"tiktok.com", "www.tiktok.com", "m.tiktok.com", "vm.tiktok.com", "vt.tiktok.com"}


def _curl_arguments(program, arguments, root):
    """只允许 TikTok 页面抓取所需的固定 curl 参数，不接受输出文件/上传/配置。"""
    from urllib.parse import urlparse
    args = [str(program)]
    target = None
    index = 0
    while index < len(arguments):
        value = str(arguments[index])
        if value in _CURL_FIXED_FLAGS:
            args.append(value)
        elif value in _CURL_VALUE_FLAGS:
            if index + 1 == len(arguments):
                raise PermissionError("curl 参数缺少值")
            index += 1
            setting = str(arguments[index])
            if value == "-w" and setting != "\n__CURL_EFFECTIVE_URL__:%{url_effective}":
                raise PermissionError("未授权的 curl 写出格式")
            if value in {"-A", "-H"} and ("\x00" in setting or "\n" in setting or "\r" in setting):
                raise PermissionError("未授权的 curl 头部")
            if value == "-x":
                parsed_proxy = urlparse(setting)
                if parsed_proxy.scheme not in {"http", "https"} or not parsed_proxy.hostname:
                    raise PermissionError("未授权的 curl 代理")
            args.extend((value, setting))
        elif value.startswith("-"):
            raise PermissionError("未验证的 curl 参数")
        else:
            if target is not None:
                raise PermissionError("curl 只允许一个目标 URL")
            parsed = urlparse(value)
            host = (parsed.hostname or "").lower().strip(".")
            if parsed.scheme not in {"http", "https"} or host not in _TIKTOK_HOSTS:
                raise PermissionError("curl 只允许 TikTok 页面 URL")
            target = value
            args.append(value)
        index += 1
    if target is None:
        raise PermissionError("curl 缺少目标 URL")
    return args


def install_tool_bridge():
    """全局薄包装只在本插件作用域生效，其他插件沿用原始API。"""
    if getattr(sys, _STATE, None):
        return
    original = asyncio.create_subprocess_exec
    original_which = shutil.which

    @functools.wraps(original)
    async def create(program, *arguments, **kwargs):
        root = current_plugin_root()
        if root is None:
            return await original(program, *arguments, **kwargs)
        program_name = Path(str(program)).name
        if program_name not in {"ffmpeg", "ffprobe", "curl"}:
            return await original(program, *arguments, **kwargs)
        if any(key in kwargs for key in ("executable", "preexec_fn", "shell", "pass_fds", "env", "cwd")):
            raise PermissionError("不能覆盖受控媒体工具的运行环境")
        if program_name == "curl":
            argv = _curl_arguments(str(program), arguments, root)
            environment = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8",
                           "HOME": str(root / "tools/ffmpeg/home"),
                           "TMPDIR": str(root / "tools/ffmpeg/tmp"),
                           "XDG_CACHE_HOME": str(root / "tools/ffmpeg/cache")}
            with _verified_process(argv[0], argv, str(root), environment):
                return await original(*argv, cwd=str(root), env=environment, **kwargs)
        validated = _arguments(program_name, arguments, root)
        prefix = ["-nostdin", "-protocol_whitelist", "file,pipe"] if program_name == "ffmpeg" else ["-protocol_whitelist", "file,pipe"]
        argv = tool_definition(root, program_name) + prefix + validated
        for name in ("tmp", "home", "cache"):
            (root / "tools/ffmpeg" / name).mkdir(parents=True, exist_ok=True)
        environment = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8",
                       "HOME": str(root / "tools/ffmpeg/home"),
                       "TMPDIR": str(root / "tools/ffmpeg/tmp"),
                       "XDG_CACHE_HOME": str(root / "tools/ffmpeg/cache")}
        # FFmpeg报告、滤镜脚本等环境变量不继承；原版仍负责超时与取消回收。
        with _verified_process(argv[0], argv, str(root), environment):
            return await original(*argv, cwd=str(root), env=environment, **kwargs)

    @functools.wraps(original_which)
    def which(command, *args, **kwargs):
        root = current_plugin_root()
        if root is not None and command in {"ffmpeg", "ffprobe"}:
            try:
                tool_definition(root, command)
            except (OSError, ValueError, KeyError, PermissionError):
                return None
            # 原版随后按名称调用asyncio，仍经上面的参数校验，不暴露任意路径别名。
            return command
        return original_which(command, *args, **kwargs)

    asyncio.create_subprocess_exec = create
    shutil.which = which
    setattr(sys, _STATE, True)


async def probe_duration(root, media_path):
    """用已校验的私有ffprobe读取本地媒体时长（秒）。"""
    root = Path(root).resolve()
    media_path = _local(str(media_path), root)
    process = await asyncio.create_subprocess_exec(
        "ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json",
        media_path, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, err = await process.communicate()
    if process.returncode != 0:
        raise RuntimeError("读取媒体时长失败")
    try:
        return float(json.loads(out.decode("utf-8", "ignore"))["format"]["duration"])
    except (ValueError, KeyError, TypeError) as exc:
        raise RuntimeError("媒体时长格式异常") from exc


async def transcode_video_to_fit(root, source, target, max_bytes, duration_seconds, *, max_width=480):
    """把超限本地视频按目标体积重压到QQ官方直传上限内，只走已校验私有ffmpeg。"""
    root = Path(root).resolve()
    launcher = tool_definition(root, "ffmpeg")
    source = _local(str(source), root, must_exist=True)
    destination = Path(target)
    if not destination.is_absolute() or not destination.resolve().is_relative_to(root):
        raise PermissionError("压缩输出越界")
    duration = max(1.0, float(duration_seconds or 1))
    environment = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8",
                   "HOME": str(root / "tools/ffmpeg/home"),
                   "TMPDIR": str(root / "tools/ffmpeg/tmp")}
    Path(environment["TMPDIR"]).mkdir(parents=True, exist_ok=True)
    budget = int(max_bytes)
    for _ in range(3):
        total_kbps = max(80.0, budget * 8 / duration / 1000 * 0.9)
        video_kbps = max(60, int(total_kbps - 56))
        argv = launcher + [
            "-y", "-nostdin", "-hide_banner", "-loglevel", "error", "-i", source,
            "-vf", f"scale={int(max_width)}:-2", "-c:v", "libx264", "-preset", "veryfast",
            "-b:v", f"{video_kbps}k", "-maxrate", f"{int(video_kbps * 1.3)}k",
            "-bufsize", f"{video_kbps * 2}k", "-c:a", "aac", "-b:a", "48k",
            "-movflags", "+faststart", str(destination),
        ]
        if destination.exists():
            destination.unlink()
        with _verified_process(argv[0], argv, str(root), environment):
            process = await asyncio.create_subprocess_exec(
                *argv, cwd=str(root), env=environment,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            _, err = await process.communicate()
        if process.returncode != 0:
            raise RuntimeError("视频压缩失败：" + err.decode("utf-8", "ignore")[-200:])
        size = destination.stat().st_size
        if size <= max_bytes:
            return destination, size
        budget = budget * 3 // 4
    if destination.exists():
        destination.unlink()
    raise RuntimeError("压缩后仍超出发送上限")
