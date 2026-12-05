"""保存当前消息解析到的平台媒体直链，供发送阶段同步附带。"""

from contextvars import ContextVar


_DIRECT_LINKS: ContextVar[tuple] = ContextVar("bncr_media_direct_links", default=())
_IMAGE_LINKS: ContextVar[tuple] = ContextVar("bncr_media_image_links", default=())
_VIDEO_COVER_LINKS: ContextVar[tuple] = ContextVar("bncr_media_video_cover_links", default=())
_VIDEO_PLATFORMS: ContextVar[tuple] = ContextVar("bncr_media_video_platforms", default=())
_TIKTOK_COVERS: ContextVar[tuple] = ContextVar("bncr_media_tiktok_covers", default=())


def normalize_media_url(value) -> str:
    """剥离原版解析器的 dash/m3u8/range 前缀，返回可直接访问的地址。"""
    text = str(value or "").strip()
    if text.startswith("dash:"):
        text = text[5:].split("||", 1)[0]
    if text.startswith("m3u8:"):
        text = text[5:]
    if text.startswith("range:"):
        text = text[6:]
    return text.strip()


def clear_direct_links() -> None:
    """每条消息处理前清空，避免上一条的链接串到下一条。"""
    _DIRECT_LINKS.set(())
    _IMAGE_LINKS.set(())
    _VIDEO_COVER_LINKS.set(())
    _VIDEO_PLATFORMS.set(())
    _TIKTOK_COVERS.set(())


def set_direct_links(urls) -> None:
    """记录可信的http(s)直链，去重并保持顺序。"""
    seen = []
    for url in urls or ():
        text = normalize_media_url(url)
        if text.startswith(("http://", "https://")) and text not in seen:
            seen.append(text)
    _DIRECT_LINKS.set(tuple(seen))


def set_image_links(urls) -> None:
    """记录当前消息解析到的图片原图 CDN 地址（每个图片组取第一条）。"""
    seen = []
    for url in urls or ():
        text = normalize_media_url(url)
        if text.startswith(("http://", "https://")) and text not in seen:
            seen.append(text)
    _IMAGE_LINKS.set(tuple(seen))


def set_video_cover_links(urls) -> None:
    """记录当前消息每个视频对应的封面直链（按视频槽位保留顺序，允许同封面多视频复用）。"""
    kept = []
    for url in urls or ():
        text = normalize_media_url(url)
        if text.startswith(("http://", "https://")):
            kept.append(text)
    _VIDEO_COVER_LINKS.set(tuple(kept))


def set_video_platforms(platforms) -> None:
    """记录当前消息每个视频对应的来源平台标识。"""
    _VIDEO_PLATFORMS.set(tuple(str(p or "").strip().lower() for p in (platforms or ())))


def add_tiktok_cover_hint(url) -> None:
    """记录 TikTok 解析过程中提取到的视频封面（不修改上游返回字典结构）。"""
    text = normalize_media_url(url)
    if not text.startswith(("http://", "https://")):
        return
    existing = list(_TIKTOK_COVERS.get())
    if text not in existing:
        existing.append(text)
        _TIKTOK_COVERS.set(tuple(existing))


def get_tiktok_cover_hints() -> list:
    return list(_TIKTOK_COVERS.get())


def get_video_platforms() -> list:
    return list(_VIDEO_PLATFORMS.get())


def get_video_cover_links() -> list:
    """返回当前消息每个视频对应的封面直链。"""
    return list(_VIDEO_COVER_LINKS.get())


def get_image_links() -> list:
    """返回当前消息全部图片的原图直链。"""
    return list(_IMAGE_LINKS.get())


def get_direct_links() -> list:
    """返回当前消息全部视频各自的下载直链（每个视频取第一条可用候选）。"""
    return list(_DIRECT_LINKS.get())


def get_direct_link() -> str:
    """返回当前消息的第一条下载直链；没有则返回空字符串。"""
    links = _DIRECT_LINKS.get()
    return links[0] if links else ""
