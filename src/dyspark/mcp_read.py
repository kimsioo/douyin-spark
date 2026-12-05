"""读会话：把某个会话最近几条消息取出来。

上游 ``chat.py`` 里的 ``_JS_SEND_CONTEXT`` 本来就能从页面里读出整个消息列表
（``getMessageList``），但它只用在发送前核对收件人，没单独暴露出来。
这里把它抽成一个只读工具，供 MCP 调用。

只读，不发任何消息，不碰键盘。
"""

from __future__ import annotations

import logging
from typing import Any

from dyspark import selectors as sel
from dyspark.chat import ChatPage, PageState

log = logging.getLogger("dyspark.read")

DEFAULT_LIMIT = 20
MAX_LIMIT = 200


def read_conversation(page: Any, to: str, limit: int = DEFAULT_LIMIT) -> dict[str, Any]:
    """打开 ``to`` 这个会话，返回最近 ``limit`` 条消息。

    返回结构：

    ``{"ok": True, "status": "ok", "to": ..., "count": n, "messages": [...]}``

    每条消息带 ``from_me``、``text``、``at``（毫秒时间戳，可能为 null）。
    任何一步失败都返回 ``ok=False`` 和具体原因，不抛异常给 MCP。
    """
    limit = max(1, min(int(limit or DEFAULT_LIMIT), MAX_LIMIT))

    chat = ChatPage(page)
    chat.open(sel.CHAT_URL)

    state = chat.state()
    if state is not PageState.READY:
        return {
            "ok": False,
            "status": state.value,
            "message": "聊天页未就绪：登录可能已失效，或者停在安全验证页",
        }

    if not chat.open_conversation(to):
        return {
            "ok": False,
            "status": "not_found",
            "message": chat.last_open_error or "列表和搜索里都找不到唯一匹配的会话",
        }

    editor = chat.composer()
    if editor is None:
        return {
            "ok": False,
            "status": "no_composer",
            "message": "已打开会话，但找不到消息输入框",
        }

    context = ChatPage._send_context(editor)
    if context is None:
        return {
            "ok": False,
            "status": "unreadable",
            "message": "读不到这个会话的消息列表，页面可能还没渲染完",
        }

    items: list[dict[str, Any]] = []
    for message in context.get("messages") or []:
        created = message.get("createdAt")
        items.append(
            {
                "from_me": bool(message.get("isFromMe")),
                "text": str(message.get("content") or ""),
                "at": int(created) if isinstance(created, (int, float)) else None,
            }
        )

    items.sort(key=lambda item: item["at"] if item["at"] is not None else 0)
    picked = items[-limit:]

    return {
        "ok": True,
        "status": "ok",
        "to": to,
        "conversation": context.get("conversation"),
        "total": len(items),
        "count": len(picked),
        "messages": picked,
    }
