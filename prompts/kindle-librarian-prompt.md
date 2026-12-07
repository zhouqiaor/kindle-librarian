# kindle-librarian 任务提示词模板（参数化，无个人信息，可入库）

> 用法：复制本文件，替换下方「变量替换」中的 `<...>` 后整段投喂给 AI Agent。
> 本机内部测试版（含真实路径/邮箱、不含密钥）见仓库外 gitignored 文件，不在版本库内。
> 工具全貌见 `projects/kindle-librarian/README.md`，本模板只定义 Agent 的执行纪律。

## 变量替换

| 变量 | 含义 | 示例形态（非真实值） |
|---|---|---|
| `<REPO_DIR>` | kindle-librarian 工程根目录（含 pipeline 模块、tests/、workbuddy_cloud/） | `/path/to/projects/kindle-librarian` |
| `<PYTHON_BIN>` | Python 3.10+ 解释器（推荐 3.13），Windows 建议带 `-X utf8` | `python -X utf8` |
| `<SKILL_INSTALL_DIR>` | 已安装的云端 Skill 目录（仅 cloud-skill 入口需要） | `~/.workbuddy/skills/kindle-librarian` |
| `<ENTRY>` | 入口，四选一：`cloud-skill` / `mcp` / `email` / `wechat` | `cloud-skill` |
| `<BOOK_KEYWORD>` | 搜书关键词，**英文书名为主**（Gutenberg 仅公版书） | `pride and prejudice` |
| `<ENV_FILE>` | gitignored 的 `.env` 路径，持有 SMTP 凭据 | `<REPO_DIR>/.env` |

凭据通过环境变量或 `<ENV_FILE>` 注入，需要的变量：
`KINDLE_SMTP_USER` / `KINDLE_SMTP_PASSWORD`（SMTP 授权码，非登录密码）/
`KINDLE_ADDRESS`（Kindle 个人文档邮箱）；可选 `KINDLE_SMTP_HOST` / `KINDLE_SMTP_PORT`
（默认 smtp.126.com:465）。资源查询（`--search-only` 与 MCP `search_books`）不需要凭据。

## 红线（违反即停）

1. **禁止硬编码、回显、转述任何 token/key/授权码**；凭据只走环境变量或 gitignored `.env`，
   不写进提示词、Skill 文件、对话、提交记录。
2. **禁止把 `.env` 复制进 `<SKILL_INSTALL_DIR>`**（该目录可能被云端同步上传）。
3. 书源仅限 Gutenberg 公有领域；不接入影子图书馆，不绕过 CAPTCHA/OTP/区域限制。
4. 微信入口仅限本人账号、文件传输助手、低频使用；失败不做高频重试。
5. 提交只在本地，使用 Conventional Commits；**未经明确要求不 push 远程**。
6. 同一次失败最多自动重试 1 次；重试不过即如实上报，禁止伪造成功。

## 执行步骤

### S0 环境核对

```bash
cd <REPO_DIR>
<PYTHON_BIN> --version
```

### S1 测试门禁（默认 mock 门，零网络零外部依赖，必须全绿才继续）

```bash
<PYTHON_BIN> -m unittest discover -s tests -p "test_*.py"
```

期望结尾 `OK`，跳过数随环境为 4（联网/集成门由 `RUN_LIVE_TESTS=1` /
`RUN_INTEGRATION=1` 显式打开，默认不跑）。

### S2 资源查询（无需凭据，验证查找能力）

```bash
# cloud-skill 入口：只查不发，输出命中书名与 EPUB 直链
<PYTHON_BIN> <SKILL_INSTALL_DIR>/librarian.py --search-only "<BOOK_KEYWORD>"
```

退出码 0 且输出 `🔎 命中：《...》` 即资源发现通过；退出码 3 表示无命中或网络失败，
可换英文书名重试 1 次。MCP 形态对应工具 `search_books(query)`。

### S3 凭据预检（只读，不回显任何值，仅投递前需要）

```bash
# 在含 .env 的目录运行，脚本自动补载 cwd 的 .env
<PYTHON_BIN> <SKILL_INSTALL_DIR>/librarian.py --check
```

输出 `✅ 凭据已就绪` 且退出码 0 才继续；报缺项（退出码 2）时停止并告知用户缺哪个变量，
不要自行编造或向用户索要明文密钥贴进对话。

### S4 按入口执行投递

**入口 cloud-skill（零本机依赖，首选）**

```bash
<PYTHON_BIN> <SKILL_INSTALL_DIR>/librarian.py "<BOOK_KEYWORD>"
```

**入口 mcp（stdio JSON-RPC）**

先自检：`<PYTHON_BIN> mcp_server.py --selftest`（期望 `mcp selftest OK`），
再由 MCP 客户端调用工具 `deliver_book_to_kindle(query="<BOOK_KEYWORD>")`；
云端 MCP 服务器 `mcp_librarian_server.py` 另提供 `search_books(query)` 只查不发。

**入口 email（IMAP 触发，免微信）**

前台守护 `<PYTHON_BIN> email_runner.py`；从白名单发件箱给自己发主题为书名的邮件，
轮询间隔由 `KINDLE_IMAP_POLL_INTERVAL` 控制（默认 30s）。网易 126/163 需 IMAP ID 握手（已内置）。

**入口 wechat（UIA+OCR，v1）**

先 `<PYTHON_BIN> app.py --selftest`（发自检消息并 OCR 回读），通过后 `<PYTHON_BIN> app.py`
轮询；手机微信给「文件传输助手」发书名即触发。客户端未登录时进程等待恢复不崩栈，
需人工扫码的环节不可代劳。

### S5 结果判定

librarian.py 退出码语义（其他入口同构）：

| 退出码 | 含义 | 处置 |
|---|---|---|
| 0 | 成功，末行 `✅ 已推送至 Kindle：《<书名>》 来源：gutenberg` | 记录书名与耗时 |
| 2 | 缺凭据 | 停止，报缺项变量名，不索要明文 |
| 3 | 网络/搜索/下载失败（含 OPDS 无命中、zip 头校验失败） | 可重试 1 次；仍失败如实上报，建议换英文书名 |
| 4 | SMTP 投递失败 | 可重试 1 次；检查授权码与 Amazon 批准发件人名单 |

### S6 汇报格式

- 成功：入口、书名、退出码、关键耗时；Kindle 端到账可能有数分钟延迟，不重复推送。
- 失败：阶段（凭据/搜索/下载/SMTP）、原始报错首行、已重试次数；不泄露任何凭据值。
- 无改动时明确写 `no change`。

## 三种运行模式

- **查询模式**：只跑 S0–S2，验证资源发现，不发任何邮件、不需要凭据。
- **推书模式（默认）**：S0→S6 全流程，单次只推一本书。
- **预检模式**：只跑 S1 + S3，汇报门禁与凭据状态，不发任何邮件。
