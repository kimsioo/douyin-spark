"""MCP over Streamable HTTP: ``python -m dyspark.mcp_http``。

上游的 ``spark mcp`` 走 stdio，由客户端在本机起进程。
Aru 这类只能填 HTTP 地址的客户端连不上，所以这里把同一套工具挂到 HTTP 上。

除了上游的 15 个工具，这里多挂了两个：

- ``send_message``：上游每条消息都要重开一个浏览器、重加载一遍私信页、发完关掉，
  一条要三四十秒。这里改成一个常驻浏览器，第一次慢，后面直接复用。
- ``read_messages``：只读，把某个会话最近几条消息取出来。上游本来就能读
  （发送前核对收件人用的那段 JS），这里把它单独暴露成一个工具。
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from dyspark import __version__
from dyspark import selectors as sel
from dyspark.browser import BrowserLaunchError, chrome_kwargs
from dyspark.chat import ChatPage, PageState, SendGuardError
from dyspark.config import SettingsError, read_settings
from dyspark.mcp_read import read_conversation
from dyspark.store import DataDir

EXIT_UNAVAILABLE = 69

SENDS = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True)
READS = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=True)


class SharedBrowser:
    """保持一个浏览器上下文，同账号第二次起直接复用。

    Playwright 的同步 API 绑线程，所以这里不丢线程池，就在当前线程跑。
    单用户场景下阻塞几秒可以接受，换来的是不用每次重开浏览器。
    """

    def __init__(self) -> None:
        self._playwright = None
        self._context = None
        self._key: tuple[str, str] | None = None

    def context(self, settings, account):
        key = (str(settings.data_dir), account.name)
        if self._context is not None and self._key == key:
            return self._context

        self.close()

        from playwright.sync_api import sync_playwright

        self._playwright = sync_playwright().start()
        profile = DataDir(settings.data_dir).profile_dir(account.name)
        try:
            self._context = self._playwright.chromium.launch_persistent_context(
                str(profile), **chrome_kwargs(settings, account, on_screen=False)
            )
        except Exception:
            self.close()
            raise
        self._key = key
        return self._context

    def drop(self) -> None:
        """浏览器崩了就丢掉，下次重建。"""
        self.close()

    def close(self) -> None:
        try:
            if self._context is not None:
                self._context.close()
        except Exception:
            pass
        self._context = None
        try:
            if self._playwright is not None:
                self._playwright.stop()
        except Exception:
            pass
        self._playwright = None
        self._key = None


BROWSER = SharedBrowser()


def _page_for(browser: SharedBrowser, settings, account):
    context = browser.context(settings, account)
    return context.pages[0] if context.pages else context.new_page()


def _send_message(
    config_path: Path,
    data_dir: Path | None,
    account: str,
    to: str,
    text: str,
    dry_run: bool,
) -> dict[str, Any]:
    settings = read_settings(config_path, data_dir)
    target = settings.account(account)

    def attempt() -> dict[str, Any]:
        page = _page_for(BROWSER, settings, target)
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

    try:
        return attempt()
    except Exception as exc:
        # 浏览器可能已经被关掉或崩了，丢掉重建一次
        log = logging.getLogger("dyspark.dm")
        log.warning("send_message failed, rebuilding browser: %s", exc)
        BROWSER.drop()
        return attempt()


def _read_messages(
    config_path: Path,
    data_dir: Path | None,
    account: str,
    to: str,
    limit: int,
) -> dict[str, Any]:
    settings = read_settings(config_path, data_dir)
    target = settings.account(account)

    def attempt() -> dict[str, Any]:
        page = _page_for(BROWSER, settings, target)
        return read_conversation(page, to, limit)

    try:
        return attempt()
    except Exception as exc:
        log = logging.getLogger("dyspark.dm")
        log.warning("read_messages failed, rebuilding browser: %s", exc)
        BROWSER.drop()
        return attempt()


def add_tools(server, config_path: Path, data_dir: Path | None) -> None:
    """在已经建好的 server 上追加工具。"""

    @server.tool(
        description="给抖音好友或群聊发一条私信。account 填账号名（如 main），"
        "to 填会话显示名（好友昵称、备注名或完整群名），text 是正文。"
        "dry_run=true 只定位会话、不发送，用来先确认找对人了。"
        "发送前会核对收件人，点错人或同名会话不会发出去。",
        annotations=SENDS,
    )
    def send_message(
        account: str, to: str, text: str, dry_run: bool = False
    ) -> dict[str, Any]:
        try:
            return _send_message(config_path, data_dir, account, to, text, dry_run)
        except SettingsError as exc:
            raise ToolError(f"配置错误：{exc}") from exc
        except BrowserLaunchError as exc:
            raise ToolError(f"浏览器启动失败：{exc}") from exc

    @server.tool(
        description="读一个抖音会话最近几条消息，只读，不发任何消息。"
        "account 填账号名（如 main），to 填会话显示名（好友昵称、备注名或完整群名），"
        "limit 是取多少条（默认 20，最多 200）。"
        "每条消息带 from_me、text、at（毫秒时间戳）。",
        annotations=READS,
    )
    def read_messages(account: str, to: str, limit: int = 20) -> dict[str, Any]:
        try:
            return _read_messages(config_path, data_dir, account, to, limit)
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

    try:
        server.run("streamable-http", host=args.host, port=args.port)
    finally:
        BROWSER.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
