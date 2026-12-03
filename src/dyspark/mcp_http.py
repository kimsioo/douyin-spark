"""MCP over Streamable HTTP: ``python -m dyspark.mcp_http``.

上游的 ``spark mcp`` 走 stdio，由客户端在本机起进程。
Aru 这类只能填 HTTP 地址的客户端连不上，所以这里把同一套工具挂到 HTTP 上。

除了上游的 15 个工具，这里多挂了一个 ``send_message``：
上游只管“按名单定时发模板”，没有“给谁发什么”这个入口。
实现复用上游的 ``open_context`` 和 ``ChatPage``，不改上游一行代码。
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import Any

import anyio
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from dyspark import __version__
from dyspark import selectors as sel
from dyspark.browser import BrowserLaunchError, open_context
from dyspark.chat import ChatPage, PageState, SendGuardError
from dyspark.config import SettingsError, read_settings

EXIT_UNAVAILABLE = 69

SENDS = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True)


def _send_message(
    config_path: Path,
    data_dir: Path | None,
    account: str,
    to: str,
    text: str,
    dry_run: bool,
) -> dict[str, Any]:
    """开一个账号的浏览器会话，定位会话，发一句话。阻塞，由调用方丢线程。"""
    settings = read_settings(config_path, data_dir)
    target = settings.account(account)

    with open_context(settings, target, on_screen=False) as context:
        page = context.pages[0] if context.pages else context.new_page()
        chat = ChatPage(page)
        chat.open(sel.CHAT_URL)

        state = chat.state()
        if state is not PageState.READY:
            return {
                "ok": False,
                "status": state.value,
                "message": "聊天页未就绪：登录可能失效，或者停在安全验证页",
            }

        if not chat.open_conversation(to):
            return {
                "ok": False,
                "status": "not_found",
                "message": chat.last_open_error or "列表和搜索里都找不到唯一匹配的会话",
            }

        if dry_run:
            return {"ok": True, "status": "dry_run", "message": "已定位到会话，没有发送"}

        try:
            receipt = chat.send(text, friend=to)
        except SendGuardError as exc:
            return {"ok": False, "status": "guard", "message": str(exc)}

        return {
            "ok": bool(receipt.ok),
            "status": getattr(receipt.outcome, "value", str(receipt.outcome)),
            "reason": receipt.reason,
            "to": to,
        }


def add_tools(server, config_path: Path, data_dir: Path | None) -> None:
    """在已经建好的 server 上追加工具。"""

    @server.tool(
        description="给抖音好友或群聊发一条私信。account 填账号名（如 main），"
        "to 填会话显示名（好友昵称、备注名或完整群名），text 是正文。"
        "dry_run=true 只定位会话、不发送，用来先确认找对人了。"
        "发送前会核对收件人，点错人或同名会话不会发出去。",
        annotations=SENDS,
    )
    async def send_message(
        account: str, to: str, text: str, dry_run: bool = False
    ) -> dict[str, Any]:
        try:
            return await anyio.to_thread.run_sync(
                _send_message, config_path, data_dir, account, to, text, dry_run
            )
        except SettingsError as exc:
            raise ToolError(f"配置错误：{exc}") from exc
        except BrowserLaunchError as exc:
            raise ToolError(f"浏览器启动失败：{exc}") from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m dyspark.mcp_http",
        description="把 dyspark 的 MCP 工具挂到 HTTP 上，供远程客户端连接",
    )
    parser.add_argument("--config", type=Path, required=True, help="config.toml 路径")
    parser.add_argument("--data", type=Path, default=None, help="数据目录（默认 config 同级 data/）")
    parser.add_argument("--host", default="0.0.0.0", help="监听地址（默认 0.0.0.0）")
    parser.add_argument("--port", type=int, default=8766, help="端口（默认 8766）")
    parser.add_argument("-v", "--verbose", action="store_true", help="输出调试日志")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    log = logging.getLogger("dyspark")

    try:
        from dyspark.mcp_server import build_server
    except ImportError as exc:
        print(
            f'缺少 MCP 依赖（{exc.name or exc}）。请安装：pip install "dyspark[mcp]"',
            file=sys.stderr,
        )
        return EXIT_UNAVAILABLE

    config_path = args.config.expanduser().resolve()
    server = build_server(config_path, args.data)
    add_tools(server, config_path, args.data)

    log.info("dyspark %s MCP over HTTP on %s:%d", __version__, args.host, args.port)
    log.info("客户端地址：http://<这台机器的地址>:%d/mcp", args.port)

    # 传输层换掉，工具定义不动。
    server.run("streamable-http", host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
