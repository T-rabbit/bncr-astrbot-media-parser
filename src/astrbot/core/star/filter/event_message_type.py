"""私聊、群聊基础事件类型标志。"""

from enum import IntFlag


class EventMessageType(IntFlag):
    PRIVATE_MESSAGE = 1
    GROUP_MESSAGE = 2
    ALL = PRIVATE_MESSAGE | GROUP_MESSAGE
