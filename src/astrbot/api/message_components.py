"""消息组件及严格资源校验，不执行命令也不隐式下载。"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit


def normalize_resource(value: str) -> str:
    """只接受有效 HTTP(S) URL 或确实存在的本地普通文件。"""
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("媒体路径必须是非空字符串")
    parsed = urlsplit(value)
    if parsed.scheme in {"http", "https"}:
        if not parsed.hostname:
            raise ValueError("媒体 URL 缺少主机名")
        return value
    if parsed.scheme == "file":
        if parsed.netloc not in {"", "localhost"} or parsed.query or parsed.fragment:
            raise ValueError("只支持本机 file URL")
        value = unquote(parsed.path)
    elif parsed.scheme:
        raise ValueError(f"不支持的媒体协议：{parsed.scheme}")
    path = Path(value).expanduser().resolve()
    if not path.is_file():
        raise ValueError(f"媒体不是可用本地文件：{path}")
    return str(path)


class BaseMessageComponent:
    """组件公共类型；未知子类不会被发送器静默忽略。"""


@dataclass
class Plain(BaseMessageComponent):
    text: str


@dataclass
class _Media(BaseMessageComponent):
    file: str = ""
    url: str = ""

    @classmethod
    def fromURL(cls, url: str):
        """通过 HTTP(S) 链接创建媒体组件。"""
        if urlsplit(url).scheme not in {"http", "https"}:
            raise ValueError("fromURL 只支持 HTTP(S)")
        return cls(file=normalize_resource(url), url=url)

    @classmethod
    def fromFileSystem(cls, path: str):
        """通过本地文件创建媒体组件。"""
        if urlsplit(str(path)).scheme in {"http", "https"}:
            raise ValueError("fromFileSystem 不接受远程 URL")
        return cls(file=normalize_resource(str(path)))

    async def convert_to_file_path(self) -> str:
        """仅返回本地路径；远程资源必须交由宿主发送。"""
        path = normalize_resource(self.file or self.url)
        if urlsplit(path).scheme in {"http", "https"}:
            raise NotImplementedError("兼容层不隐式下载远程媒体")
        return path


class Image(_Media):
    """图片组件。"""


class Video(_Media):
    """视频组件。"""


class Record(_Media):
    """语音组件。"""


@dataclass
class File(_Media):
    name: str = ""


@dataclass
class Reply(BaseMessageComponent):
    id: str

    @property
    def message_str(self) -> str:
        """BNCR 只提供引用 ID，不能还原原消息正文。"""
        return ""

    @property
    def chain(self) -> list[Any]:
        """没有原消息组件；保持上游只读探测兼容，不伪造引用内容。"""
        return []


@dataclass
class At(BaseMessageComponent):
    qq: str
    name: str = ""


@dataclass
class Node(BaseMessageComponent):
    uin: str = ""
    name: str = ""
    content: list[Any] = field(default_factory=list)


@dataclass
class Nodes(BaseMessageComponent):
    nodes: list[Node] = field(default_factory=list)
