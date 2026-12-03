"""MCP over Streamable HTTP: ``python -m dyspark.mcp_http``.

上游的 ``spark mcp`` 走 stdio，由客户端在本机起进程。
Aru 这类只能填 HTTP 地址的客户端连不上，所以这里把同一套工具挂到 HTTP 上。
工具定义一行没改，改的只是传输层。
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from dyspark import __version__

EXIT_UNAVAILABLE = 69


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

    log.info("dyspark %s MCP over HTTP on %s:%d", __version__, args.host, args.port)
    log.info("客户端地址：http://<这台机器的地址>:%d/mcp", args.port)

    # 传输层换掉，工具定义不动。
    server.run("streamable-http", host=args.host, port=args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
