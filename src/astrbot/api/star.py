"""插件元数据、处理器枚举与显式宿主发送回调。"""

import inspect
from dataclasses import dataclass
from typing import Any, Callable

from .event import AstrMessageEvent, FilterSpec


class Context:
    """仅实现显式注入的主动发送，不假装拥有 LLM 或机器人客户端。"""

    def __init__(self, *, send_message: Callable | None = None):
        self._send_message_callback = send_message

    async def send_message(self, session: str, message_chain: Any) -> Any:
        if self._send_message_callback is None:
            raise NotImplementedError("宿主未配置 Context.send_message 回调")
        result = self._send_message_callback(session, message_chain)
        return await result if inspect.isawaitable(result) else result

    def __getattr__(self, name: str):
        raise NotImplementedError(f"兼容层尚未实现 Context.{name}")


class Star:
    """保存宿主上下文，生命周期由 loader 管理。"""

    def __init__(self, context: Context):
        self.context = context


def register(name: str, author: str, desc: str, version: str, repo: str | None = None):
    """保存插件元数据，不进行隐藏的全局实例注册。"""
    def decorator(cls):
        cls.__astrbot_metadata__ = {
            "name": name, "author": author, "desc": desc, "version": version, "repo": repo,
        }
        return cls
    return decorator


@dataclass(frozen=True)
class Handler:
    name: str
    callback: Callable
    filters: tuple[FilterSpec, ...]

    def matches(self, event: AstrMessageEvent) -> bool:
        return all(spec.matches(event) for spec in self.filters)


def iter_handlers(plugin: Star):
    """按类定义顺序枚举绑定处理器，覆盖方法使用最派生实现。"""
    names = {}
    for cls in reversed(type(plugin).__mro__):
        names.update(vars(cls))
    for name in names:
        callback = getattr(plugin, name, None)
        specs = getattr(callback, "__astrbot_filters__", None)
        if specs is not None:
            yield Handler(name, callback, tuple(specs))
