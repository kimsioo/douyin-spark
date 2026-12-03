# 来源与改动

本仓库 fork 自 [langbyyi/douyin-spark](https://github.com/langbyyi/douyin-spark)。

原项目采用 MIT License，版权归原作者所有，`LICENSE` 文件原样保留，没有修改。

## 我们加了什么

- `src/dyspark/mcp_http.py`：把 MCP 从 stdio 换成 Streamable HTTP，供只能填地址的客户端（例如 Aru）连接。工具定义没有重写，只换传输层。
- `docs/mcp-http.md`：这一层的使用说明。

## 改了什么

除上面两个文件外，没有改动上游代码。上游更新时可以直接合。

## 许可

沿用 MIT。原版权声明见 `LICENSE`。
