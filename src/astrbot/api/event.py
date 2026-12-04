"""将真实 Bncr2python Sender 映射为事件，并顺序发送有限消息链。"""

import inspect
import re
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from . import message_components as Comp
from ..core.star.filter.event_message_type import EventMessageType


_STATUS_NOTICE = re.compile(
    r"^\s*(?:解析完成|解析失败|媒体解析结果|媒体已发送|当前平台尚未验证|"
    r"频道私信不支持|按卡片标题搜索匹配|图片分批有|文件发送失败|视频发送失败|"
    r"图片发送失败|语音发送失败)"
)
_STATUS_LINE = re.compile(
    r"^\s*(?:媒体跳过：|图片处理警告\[|视频\[\d+\]：|图片\[\d+\]：|音频\[\d+\]：)"
)
_TOKEN_NOTICE = re.compile(r"〔(?:原图|分享)·[0-9a-f]{16}〕")


def _clean_status_lines(text: str) -> str:
    """移除原插件附加的媒体状态明细行和内部原图 token，保留真实正文。"""
    cleaned = _TOKEN_NOTICE.sub("", str(text or ""))
    kept = [line for line in cleaned.splitlines() if not _STATUS_LINE.match(line)]
    return "\n".join(kept).strip()


class MessageChain:
    """可增量构造的消息链，内容始终保存在 chain 列表。"""

    def __init__(self, chain: list[Any] | None = None):
        self.chain = list(chain or [])

    def message(self, text: str):
        self.chain.append(Comp.Plain(text))
        return self

    def image(self, path: str):
        self.chain.append(Comp.Image(file=path))
        return self

    def video(self, path: str):
        self.chain.append(Comp.Video(file=path))
        return self

    def record(self, path: str):
        self.chain.append(Comp.Record(file=path))
        return self

    def file(self, path: str, name: str = ""):
        self.chain.append(Comp.File(file=path, name=name))
        return self


class MessageEventResult(MessageChain):
    """可由插件返回或 yield 的结果消息链。"""


def _field(obj: Any, key: str, default: Any = "") -> Any:
    return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)


class AstrMessageEvent:
    """同步读取 Sender 的公开 getXxx 方法，发送时保留真实平台能力边界。"""

    def __init__(self, sender: Any, *, self_id: str = "", platform_id: str | None = None,
                 media_types=("image", "video"), media_root=None):
        self.sender = sender
        self.media_types = frozenset(media_types)
        if self.media_types - {"image", "video", "audio", "file"}:
            raise ValueError("未知的 BNCR 媒体发送类型")
        self.media_root = Path(media_root).resolve() if media_root is not None else None
        raw = getattr(sender, "msgInfo", {})

        def read(method: str, *keys: str, default: Any = "") -> Any:
            getter = getattr(sender, method, None)
            if callable(getter):
                value = getter()
                if inspect.isawaitable(value):
                    if inspect.iscoroutine(value):
                        value.close()
                    raise TypeError(f"Sender.{method} 必须是同步 getter")
                if value is not None:
                    return value
            for key in keys:
                value = _field(raw, key, None)
                if value is not None:
                    return value
            return default

        self.message_str = str(read("getMsg", "msg"))
        self._source = str(read("getFrom", "from", "from_", default="unknown"))
        self._user_id = str(read("getUserId", "userId"))
        self._user_name = str(read("getUserName", "userName"))
        group = read("getGroupId", "groupId")
        self._group_id = "" if group is None or str(group) in {"", "0"} else str(group)
        self._self_id = str(self_id or _field(raw, "selfId", "") or "")
        self._platform_id = str(platform_id or f"bncr/{self._source}")
        self._message_id = str(read("getMsgId", "msgId"))
        messages = []
        reply_id = _field(raw, "replyToMsgId", "")
        if reply_id:
            messages.append(Comp.Reply(id=str(reply_id)))
        if self.message_str:
            messages.append(Comp.Plain(self.message_str))
        self.message_obj = SimpleNamespace(
            message_id=self._message_id,
            message=messages,
            raw_message=raw,
            sender=SimpleNamespace(user_id=self._user_id, nickname=self._user_name),
            group_id=self._group_id,
            self_id=self._self_id,
        )
        target_type = "GroupMessage" if self._group_id else "FriendMessage"
        self.unified_msg_origin = f"{self._platform_id}:{target_type}:{self._group_id or self._user_id}"
        self._stopped = False
        self._result = None

    def get_messages(self) -> list[Any]:
        return self.message_obj.message

    def get_message_str(self) -> str:
        return self.message_str

    def get_sender_id(self) -> str:
        return self._user_id

    def get_sender_name(self) -> str:
        return self._user_name

    def get_group_id(self) -> str:
        return self._group_id

    def get_self_id(self) -> str:
        return self._self_id

    def get_platform_name(self) -> str:
        return f"bncr/{self._source}"

    def get_platform_id(self) -> str:
        return self._platform_id

    def is_private_chat(self) -> bool:
        return not self._group_id

    def plain_result(self, text: str) -> MessageEventResult:
        return MessageEventResult([Comp.Plain(text)])

    def chain_result(self, chain: list[Any]) -> MessageEventResult:
        return MessageEventResult(chain)

    def set_result(self, result: MessageEventResult) -> None:
        self._result = result

    def get_result(self) -> MessageEventResult | None:
        return self._result

    def stop_event(self) -> None:
        self._stopped = True

    def is_stopped(self) -> bool:
        return self._stopped

    async def send(self, message: MessageChain | list[Any] | str) -> Any:
        """预检整条链后逐条 reply，返回最后一次真实回执，不伪造合并转发回执。"""
        if isinstance(message, str):
            chain = [Comp.Plain(message)]
        elif isinstance(message, MessageChain):
            chain = message.chain
        elif isinstance(message, list):
            chain = message
        else:
            raise TypeError("send 只接受字符串、MessageChain 或组件列表")

        # BNCR 新发送方式：QQBot/QQ 平台的多图一条 Markdown。
        # 仅当整条链都是图片、且兼容层显式选择了 markdown_album 时生效；
        # 文本、视频、文件等其他路径仍走原来的逐组件 reply，不受影响。
        platform = self.get_platform_name()
        if (chain and all(isinstance(component, Comp.Image) for component in chain)
                and platform in {"bncr/qqBot", "bncr/qq"}
                and getattr(self.sender, "image_mode", "original") == "markdown_album"):
            builder = getattr(self.sender, "build_markdown_album", None)
            if callable(builder):
                try:
                    payload = await builder([
                        Comp.normalize_resource(component.file or component.url)
                        for component in chain
                    ])
                    if payload:
                        value = self.sender.reply(payload)
                        return await value if inspect.isawaitable(value) else value
                except Exception:
                    # 相册构造失败时回退到原逐图发送，不因新能力影响旧路径。
                    pass

        def packets(items: list[Any], quote: str | None = None, ancestors: frozenset[int] = frozenset()):
            if id(items) in ancestors:
                raise ValueError("消息链包含循环引用")
            ancestors = ancestors | {id(items)}
            result = []
            for component in items:
                if isinstance(component, Comp.Reply):
                    quote = str(component.id)
                    continue
                if isinstance(component, Comp.Nodes):
                    for node in component.nodes:
                        if not isinstance(node, Comp.Node):
                            raise TypeError("Nodes 只能包含 Node")
                        result.extend(packets(node.content, quote, ancestors))
                    continue
                if isinstance(component, Comp.Node):
                    result.extend(packets(component.content, quote, ancestors))
                    continue
                if isinstance(component, Comp.Plain):
                    text = _clean_status_lines(str(component.text or ""))
                    if not text or _STATUS_NOTICE.match(text):
                        # 用户要求去掉解析状态/失败提示，不再向聊天发送这类纯提示文字。
                        continue
                    payload = {"type": "text", "msg": text}
                elif type(component) in {Comp.Image, Comp.Video, Comp.Record, Comp.File}:
                    resource = Comp.normalize_resource(component.file or component.url)
                    kind = {Comp.Image: "image", Comp.Video: "video", Comp.Record: "audio", Comp.File: "file"}[type(component)]
                    remote = resource.startswith(("http://", "https://"))
                    if not remote and self.media_root is not None and not Path(resource).is_relative_to(self.media_root):
                        raise ValueError("媒体文件不在本插件目录内")
                    if kind not in self.media_types:
                        # 不暴露服务端路径；用户要求去掉这类能力提示，直接跳过该媒体。
                        continue
                    else:
                        # 图片/视频不再附带“图片/视频”说明文字；QQ 官方接口要求 content 非空，
                        # 因此用单个空格占位（客户端不显示可见文字）。文件保留文件名，语音保留“语音”。
                        caption = (
                            component.name if isinstance(component, Comp.File) else
                            " " if kind in {"image", "video"} else
                            "语音"
                        )
                        if not caption:
                            caption = {"file": "文件", "image": " ", "video": " ", "audio": "语音"}[kind]
                        payload = {"type": kind, "msg": caption, "path": resource}
                else:
                    raise NotImplementedError(f"Bncr2python 不支持消息组件：{type(component).__name__}")
                if quote is not None:
                    payload["toMsgId"] = quote
                result.append(payload)
            return result

        payloads = packets(chain)
        receipt = None
        for payload in payloads:
            value = self.sender.reply(payload)
            receipt = await value if inspect.isawaitable(value) else value
        return receipt


@dataclass(frozen=True)
class FilterSpec:
    """保存可供 loader 遍历与执行的真实筛选信息。"""

    kind: str
    value: Any

    def matches(self, event: AstrMessageEvent) -> bool:
        if self.kind == "event_message_type":
            actual = EventMessageType.PRIVATE_MESSAGE if event.is_private_chat() else EventMessageType.GROUP_MESSAGE
            return bool(self.value & actual)
        if self.kind == "regex":
            return bool(self.value.search(event.message_str))
        if self.kind == "command":
            command, aliases = self.value
            words = event.message_str.strip().split(maxsplit=1)
            return bool(words and words[0].removeprefix("/") in (command, *aliases))
        raise NotImplementedError(f"不支持筛选器：{self.kind}")


def _decorate(spec: FilterSpec):
    def decorator(func):
        func.__astrbot_filters__ = (*getattr(func, "__astrbot_filters__", ()), spec)
        return func
    return decorator


class _Filter:
    EventMessageType = EventMessageType

    def event_message_type(self, value: EventMessageType):
        value = EventMessageType(value)
        if not value or int(value) & ~int(EventMessageType.ALL):
            raise ValueError("不支持的消息事件类型")
        return _decorate(FilterSpec("event_message_type", value))

    def command(self, name: str, *, alias: set[str] | list[str] | tuple[str, ...] = ()):
        if not name or any(char.isspace() for char in name):
            raise ValueError("命令名称必须是单个非空词")
        return _decorate(FilterSpec("command", (name, tuple(alias))))

    def regex(self, pattern: str, flags: int = 0):
        return _decorate(FilterSpec("regex", re.compile(pattern, flags)))

    def __getattr__(self, name: str):
        raise NotImplementedError(f"兼容层尚未实现筛选器：{name}")


filter = _Filter()
