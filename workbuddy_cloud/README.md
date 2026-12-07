# kindle-librarian

零第三方依赖的 Kindle 馆员工具（Python 3.10+，仅标准库），覆盖全流程：
Gutenberg 公版书 OPDS **资源查询** → EPUB 下载（zip 头校验）→ SMTP_SSL 直推 Kindle 个人文档邮箱。

## 两种用法

```bash
# 1. 一次性命令（uvx，无需安装）
export KINDLE_SMTP_USER=you@126.com KINDLE_SMTP_PASSWORD=xxxx KINDLE_ADDRESS=you@kindle.com
uvx --from kindle-librarian kindle-librarian --search-only "sherlock"  # 只查资源，无需凭据
uvx --from kindle-librarian kindle-librarian "sherlock holmes"         # 查书→获取→推送

# 2. MCP stdio 服务器（WorkBuddy/任意 MCP 客户端）
uvx --from kindle-librarian kindle-librarian-mcp
#   暴露两个工具：
#   search_books(query)           只查资源，返回书名与 EPUB 直链，不需要凭据
#   deliver_book_to_kindle(query) 查书→下载→SMTP 直推全流程
python mcp_librarian_server.py --selftest
```

## 凭据（只走环境变量，禁止写入文件/对话）

| 变量 | 必填 | 说明 |
|---|---|---|
| `KINDLE_SMTP_USER` | 投递必填 | 发件邮箱（`--search-only` 不需要） |
| `KINDLE_SMTP_PASSWORD` | 投递必填 | SMTP 授权码（非登录密码） |
| `KINDLE_ADDRESS` | 投递必填 | Kindle 个人文档邮箱，发件人须在 Amazon 批准名单 |
| `KINDLE_SMTP_HOST` / `KINDLE_SMTP_PORT` | 否 | 默认 smtp.126.com:465 |

## 边界

- 书源仅 Gutenberg 公有领域内容（英文为主），不接入任何影子图书馆/版权书源。
- 不采集、不上传用户凭据；stdio 进程在本机/沙箱内运行，无任何第三方遥测端点。
- Gutenberg 间歇 SSL EOF 已内置 3 次退避重试；退出码 0 成功 / 2 缺凭据 / 3 搜书失败 / 4 投递失败。
- Windows GBK 控制台自动降级 emoji 输出（errors="replace"），不崩进程；设 `PYTHONUTF8=1` 可获完整符号。
