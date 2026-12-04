"""将BNCR保留的卡片链接交给原解析器，无链接B站卡片复用原版同标题检索。"""

import asyncio
from dataclasses import dataclass
import json
import re

import aiohttp

from astrbot.api.event import AstrMessageEvent

_SOURCE = re.compile(r'^\s*source\s*[:：]\s*([^\r\n]+)', re.M | re.I)
_TITLE = re.compile(r'^\s*title\s*[:：]\s*([^\r\n]+)', re.M | re.I)


@dataclass(frozen=True)
class CardData:
    is_card: bool
    text: str
    title: str = ''
    bilibili: bool = False


def card_data(sender):
    """有界读取标准卡片字段，不反射全部属性、不输出原始消息或账号数据。"""
    text = str(sender.getMsg() or '')[:65536]
    strings = [text]
    mappings = []
    visited = set()
    budget = [65536]

    def visit(value, depth=0):
        if depth > 7 or len(visited) >= 128 or budget[0] <= 0:
            return
        if isinstance(value, (dict, list)):
            if id(value) in visited:
                return
            visited.add(id(value))
        if isinstance(value, dict):
            mappings.append(value)
            for key in ('msg', 'data', 'raw_message', 'message', 'card', 'content', 'json',
                        'ark', 'ark_data', 'meta', 'detail_1', 'news', 'fields', 'url',
                        'qqdocurl', 'jumpUrl', 'jump_url', 'target_url', 'desc', 'title'):
                if key in value:
                    visit(value[key], depth + 1)
        elif isinstance(value, list):
            for child in value[:32]:
                visit(child, depth + 1)
        elif isinstance(value, str):
            value = value[:budget[0]]
            budget[0] -= len(value)
            strings.append(value)
            if value.lstrip().startswith(('{', '[')):
                try:
                    visit(json.loads(value), depth + 1)
                except (ValueError, RecursionError):
                    pass

    raw = getattr(sender, 'msgInfo', {})
    if not isinstance(raw, dict):
        raw = {key: getattr(raw, key, None) for key in
               ('msg', 'data', 'raw_message', 'message', 'card', 'content', 'json', 'ark_data')}
    visit(raw)
    visit(text)
    marked = '[卡片消息]' in text or '[QQ小程序]' in text or '[CQ:json' in text
    marked = marked or any(
        item.get('type') == 'json' or 'ark_data' in item or 'meta' in item and 'app' in item
        for item in mappings)
    source_match = _SOURCE.search(text)
    sources = [source_match.group(1).strip()] if source_match else []
    for item in mappings:
        sources.extend(str(item.get(key) or '') for key in ('source', 'app', 'prompt'))
    is_bili = any(value in ('哔哩哔哩', 'bilibili') or 'com.tencent.bilibili' in value
                  for value in sources)
    title_match = _TITLE.search(text)
    title = title_match.group(1).strip() if title_match else ''
    if not title:
        for item in mappings:
            candidate = item.get('title')
            if isinstance(candidate, str) and candidate.strip() and len(candidate.strip()) <= 500:
                title = candidate.strip()
                break
    return CardData(bool(marked), '\n'.join(strings), title[:500], is_bili)


class CardSender:
    """只替换本次解析使用的文本，保留原Sender路由、引用及msgInfo。"""

    def __init__(self, sender, message):
        self._sender = sender
        self._message = message

    def __getattr__(self, name):
        return getattr(self._sender, name)

    def getMsg(self):
        return self._message


async def prepare_card_sender(instance, sender):
    """只对卡片做预处理；权限、输出开关和自动触发规则沿用当前原版配置。"""
    card = card_data(sender)
    if not card.is_card:
        return sender
    event = AstrMessageEvent(sender)
    cfg = instance.config_manager
    if not cfg.permission.check(event.is_private_chat(), event.get_sender_id(),
                                event.get_group_id() or None):
        return None
    if not cfg.trigger.should_parse(str(sender.getMsg() or '')):
        return None
    # source_logo和preview虽有HTTP地址，却不是媒体分享链接，交原版路由识别后再采用。
    links = instance.parser_manager.extract_all_links(card.text)
    links = instance._filter_links_by_output(links)
    if links:
        urls = list(dict.fromkeys(link for link, _ in links))
        return CardSender(sender, str(sender.getMsg() or '') + '\n' + '\n'.join(urls))
    if not card.bilibili or not card.title:
        return None
    if not cfg.parser_output.controller_has_any_output('bilibili'):
        return None
    parser = instance.bilibili_parser
    if parser is None:
        return None
    records = instance.parse_record_manager
    if records.enabled:
        # 检索采用独立命名空间；原版正式解析仍计一次，避免同条卡片消耗两次用户额度。
        user_key = 'bncr-card-search:' + records.build_user_key(event.get_platform_name(), event.get_sender_id())
        if not await asyncio.to_thread(records.try_acquire_user_attempt, user_key):
            return None
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20),
                                     cookie_jar=aiohttp.DummyCookieJar()) as session:
        try:
            async with asyncio.timeout(20):
                url = await parser.search_video_by_title(card.title, session)
        except asyncio.TimeoutError:
            url = None
    if not url:
        return None
    if not instance.parser_manager.extract_all_links(url):
        raise ValueError('标题检索结果未通过原版链接路由验证')
    return CardSender(sender, str(sender.getMsg() or '') + '\n' + url)
