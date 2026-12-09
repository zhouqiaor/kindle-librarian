# wechat-kindle 查书推 Kindle 助手

发关键词 → 搜电子书 → 邮件直推 EPUB 到 Kindle。
本机原生运行（Windows 11 + Python 3.13），**不使用 Docker**。三个并列入口共用同一条 BookPipeline：

| 入口 | 触发方式 | 需要微信 | 模块 |
|---|---|---|---|
| ① 微信 UIA+OCR（v1） | 手机微信给「文件传输助手」发书名 | 是（PC 微信登录） | `wx_uia.py` + `app.py` |
| ② 邮件触发 | 任意邮件 App 给自己发主题为书名的邮件 | 否 | `receiver_email.py` + `email_runner.py` |
| ③ WorkBuddy MCP | WorkBuddy 对话里说「把某书推到 Kindle」 | 否 | `mcp_server.py`（stdio JSON-RPC，纯标准库） |
| ④ WorkBuddy 云端 Skill | 云端会话说「查某书 / 把某书推到 Kindle」 | 否、且**不依赖本机进程** | `workbuddy_cloud/`（单文件零依赖 `librarian.py`） |

## 架构与数据流

```
微信 4.x 客户端「文件传输助手」（手机微信发消息即入口）
  │ UIA 定位消息区矩形（wx_uia.py，不注入、不碰协议）
  │ GDI 抓屏 2x 放大 → Windows 内置 OCR（ocr_capture.ps1，WinRT，零第三方 OCR 依赖）
  ▼
app.py：去重 / 指令解析（/ping /help，其余视为书名）
  ▼
BookPipeline.run(query)（pipeline.py，默认三阶段）
  ├─ 1. search   Gutenberg OPDS（主，EPUB 直链）+ Open Library（补，元数据）
  ├─ 2. download 流式拉取 EPUB，空文件报错
  └─ 3. send     SMTP_SSL 465 + 授权码 → {user}@kindle.com（EPUB 直推）
```

**消息读取为什么走 OCR**：4.x 消息区是 `mmui::RecyclerListView`
（automationId `chat_message_list`），气泡虚拟化渲染，UIA 树中没有任何消息节点
（RawViewWalker 实测 0 子节点、无 TextPattern）。UIA 负责定位矩形与发送，
OCR 负责读取，两者各司其职；OCR 运行器可注入，离线单测用假 TSV 全覆盖。

**为什么不转 MOBI**：亚马逊现行 Send to Kindle 官方清单（2026-12-06 实抓）为
HTML/RTF/TXT/图片/PDF/**EPUB**，MOBI 已从文档移除；EPUB 由亚马逊服务端免费转码。
Calibre 转换降级为可选能力（`BookPipeline(convert_book=True)`），默认链路无此依赖。

## 模块（全部依赖注入，可离线单测）

| 文件 | 职责 |
|---|---|
| `config.py` | 环境变量/`.env` 加载、Calibre 路径探测 |
| `search.py` | Gutenberg 两级 OPDS 解析、二级 acquisition 链接校验（`resolve_epub_url`，失败回退约定直链）、Open Library、**中文本地索引检索 `search_gutenberg_zh` + CJK 自动路由**、EPUB 流式下载（40MB 上限，超限删半成品；主站故障按 pglaf/ODU 镜像顺序兜底） |
| `convert.py` | 可选：Calibre epub→mobi（默认链路不调用） |
| `send.py` | 邮件构造与 SMTP 投递（EPUB MIME 归一 `application/epub+zip`，主题前缀可配置） |
| `pipeline.py` | 三/四阶段编排、失败隔离、send 失败保留附件可重试、自建临时目录用完即清（注入的 workdir 归调用方，绝不删除） |
| `wx_uia.py` | 微信 4.x UIA+OCR 适配器：会话打开/TSV 解析/行聚合/左右判定/粘贴发送 |
| `ocr_capture.ps1` | GDI 抓屏 + 2x 放大 + WinRT OCR，输出词级 TSV（屏幕绝对坐标） |
| `capture_window.ps1` / `ocr_image.ps1` | 诊断备用：PrintWindow 抓 HWND、对已有图片 OCR |
| `app.py` | 入口①轮询编排、去重防自激、指令解析、日志、`--probe/--selftest/--once`、客户端自愈 |
| `receiver_email.py` | 入口②通道：IMAP 轮询 UNSEEN、网易 ID 握手、发件人白名单、采纳才标已读、SMTP 回执 |
| `email_runner.py` | 入口②运行器：IMAP 轮询→流水线→回执循环，通道异常不杀进程 |
| `mcp_server.py` | 入口③：零依赖 stdio MCP 服务器，工具 `deliver_book_to_kindle(query)`，延迟加载 `.env` |
| `workbuddy_cloud/` | 入口④：云端 Skill 包（`SKILL.md` + `librarian.py` + `mcp_librarian_server.py` + `zh_index_data.py` 中文索引数据模块），仅标准库零第三方依赖、无微信无本机依赖、密钥走 secrets；CLI 支持 `--search-only` 只查不发，CJK 查询自动走随包索引，MCP 暴露 `search_books` / `deliver_book_to_kindle` 双工具 |
| `tools/build_zh_index.py` | 构建期工具：从 `pg_catalog.csv.gz`（或 Gutendex 分页）离线生成中文馆藏索引，zhconv 仅构建期可选依赖，运行期零依赖；产物 `gutenberg_zh_index.json` + `workbuddy_cloud/zh_index_data.py`，建议季度刷新 |
| `e2e_live.py` | 真机 E2E 驱动：注入书名→全链路→校验微信回复（150s 超时） |

## 测试门禁（三级，当前 180 通过 / 8 跳过，共 188 测试全绿；`RUN_LIVE_TESTS=1` 联网门 186 通过 / 2 跳过，2026-12-09 实跑通过）

```bash
# 1. 默认：纯 mock，零网络零外部依赖
python -X utf8 -m unittest discover -s tests -p "test_*.py"

# 2. 联网测试（Gutenberg/Open Library 真实 API）
RUN_LIVE_TESTS=1 python -X utf8 -m unittest discover -s tests -p "test_*.py"

# 3. 全量：联网 + 真实下载准 E2E（搜索→下载 EPUB→假 sender，不发真邮件）
RUN_INTEGRATION=1 RUN_LIVE_TESTS=1 python -X utf8 -m unittest discover -s tests -p "test_*.py"
```

## 配置与运行

```bash
pip install -r requirements.txt
cp .env.example .env       # 填入 126 授权码与 Kindle 地址（.env 已 gitignore）
```

**入口①（微信，v1）**

```bash
python -X utf8 app.py --selftest  # 打开文件传输助手，发自检消息并 OCR 回读
python -X utf8 e2e_live.py "sherlock holmes"  # 真机全链路（搜书→下载→真发 Kindle）
python -X utf8 app.py             # 正式轮询；手机给文件传输助手发书名即触发
python -X utf8 app.py --probe     # 导出消息区控件树，版本升级后校准选择器
```

**入口②（邮件，免微信）**：手机任意邮件 App 给白名单内邮箱发一封主题为书名的邮件，
`email_runner` 轮询 IMAP 未读 → 流水线 → 回信回执。网易 126/163 登录后强制 IMAP ID
握手（已内置），否则报 `Unsafe Login`。

```bash
python -X utf8 email_runner.py    # 前台守护，间隔由 KINDLE_IMAP_POLL_INTERVAL 控制
```

**入口③（WorkBuddy MCP，免微信）**：纯标准库 stdio MCP 服务器，与本机
`~/.workbuddy/connectors/weknora_mcp_server.py` 同型。服务器启动时自动读取项目目录
`.env`，**mcp.json 不落任何密钥**。

```bash
python -X utf8 mcp_server.py --selftest   # 协议握手自检，不联网不发信
```

注册（路径按本机实际）——**注意：WorkBuddy 5.12.3 实测只读插件化注册表
（`enabledPlugins` / 连接器管理），`~/.workbuddy/mcp.json` 中自定义 server 不会被加载**
（日志无 `custom-mcp:wechat-kindle`、无对应 Python 子进程）。旧版可直接编辑该文件：

```json
"wechat-kindle": {
  "command": "C:/Users/<you>/.workbuddy/binaries/python/versions/3.13.12/python.exe",
  "args": ["C:/path/to/kindle-librarian/mcp_server.py"]
}
```

5.12.3 请在「专家·技能·连接器」界面添加自定义 MCP 并信任；注册成功后，对话中说
「把 sherlock holmes 推到我的 Kindle」，agent 即调用工具 `deliver_book_to_kindle`。
若桌面端接入受阻，直接用入口④（云端 Skill），不依赖桌面 MCP 注册。

| 环境变量 | 说明 |
|---|---|
| `KINDLE_SMTP_USER` / `KINDLE_SMTP_PASSWORD` | 126 邮箱与**授权码**（非登录密码） |
| `KINDLE_ADDRESS` | `xxx@kindle.com`，发件人须在 Amazon 批准名单 |
| `KINDLE_EMAIL_SUBJECT_PREFIX` | 可选：邮件主题前缀，最终主题为「前缀: 书名」，留空回退默认 `kindle-librarian` |
| `WX_TARGET_CHAT` / `WX_POLL_INTERVAL` | 仅入口①：监听会话名（默认文件传输助手）/ 轮询秒数（默认 5） |
| `KINDLE_IMAP_*` / `KINDLE_TRIGGER_SENDERS` | 仅入口②：缺省从 SMTP 派生，白名单缺省只信任自己 |
| `KINDLE_IMAP_POLL_INTERVAL` | 仅入口②：轮询秒数，默认 30 |

**入口④（WorkBuddy 云端 Skill，真正脱离本机）**：`workbuddy_cloud/` 是一个自包含 skill，
品牌名 **kindle-librarian**——`librarian.py` 仅用 Python 3 标准库（`urllib` + `smtplib`），
不需要 pip、不需要微信、不需要任何本机进程，覆盖查书→取书→推书全流程：

```bash
python librarian.py --search-only "sherlock"   # 只查资源：书名+EPUB 直链，无需凭据、不发信
python librarian.py --check                    # 投递前凭据预检（不回显值）
python librarian.py "sherlock holmes"          # 全流程：查书→下载校验→SMTP 直推
```

投递凭据通过云端 secrets 注入 `KINDLE_SMTP_USER` /
`KINDLE_SMTP_PASSWORD` / `KINDLE_ADDRESS`（禁止写进 skill 文件或对话）。
同目录 `mcp_librarian_server.py` 是零依赖 MCP 服务器，暴露 `search_books(query)`
（只查不发）与 `deliver_book_to_kindle(query)`（全流程）两个工具。

导入方式：把 `workbuddy_cloud/` 整个目录上传为 WorkBuddy 云端 Skill，
或直接把 `SKILL.md` + `librarian.py` 贴进云端 skill 编辑器；云端沙箱需有 Python 3、
Gutenberg 443 出口，投递还需 SMTP 465 出口。云端能力限制（是否可设 secrets/是否允许 SMTP 出站）
尚未实测；**脚本执行体已在本机用真实凭据完成端到端推书验证（2026-12-07，退出码 0）**。

## Agent 提示词

- [`prompts/kindle-librarian-prompt.md`](prompts/kindle-librarian-prompt.md)：参数化任务提示词模板，
  无个人信息、无密钥，可入库可外发；含变量替换表、红线、四入口执行步骤、退出码处置矩阵与查询/推书/预检三种运行模式。
- 含本机真实路径/邮箱的内部测试提示词放在 gitignored 的 `.scratch/`（不入库、不外发），授权码不落任何提示词文件。

## WorkBuddy 连接器市场上架准备（`marketplace/kindle-librarian/`）

按本机已下载的官方市场包真实结构组织（取证于 `~/.workbuddy/connectors-marketplace`）：

- `mcp.json`：stdio + `uvx --from kindle-librarian kindle-librarian-mcp` 形态
  （对标市场内 `zwcad-mcp` 的 Python uvx 先例），凭据用 `${KINDLE_*}` 占位；
- `token-schema.json`：SMTP 授权码（password 类型）等 5 个表单字段，对标 `amazingdata-mcp`
  的占位符注入模式，密钥不进文件、不进对话；
- `workbuddy_cloud/pyproject.toml`：零依赖 PyPI 包骨架（包名 `kindle-librarian`，
  2026-12-07 已核验 PyPI/GitHub 同名均未占用），console-script 已就绪。

上架步骤、合规自查与待确认项（提交门户/个人开发者资质/图标/顶层清单）见
[marketplace/kindle-librarian/PUBLISHING.md](marketplace/kindle-librarian/PUBLISHING.md)。
当前只完成包骨架与本地验证，**未发布 PyPI、未提交市场审核**。

## UIA+OCR 路线的已知边界（微信 4.2.1.9 / 4.2.1.11 实测）

- 控件锚点已实测两版一致：主窗 `mmui::MainWindow`、会话列表 `session_list`
  （项 `session_item_<名称>`）、消息区 `chat_message_list`（虚拟化，UIA 0 子节点）、
  输入 `chat_input_field`、聊天标题 `current_chat_name_label`；
  中文必须剪贴板粘贴（SendKeys 不支持 IME）。
- **OCR 读消息的前提是窗口可见且渲染器健康**：微信消息面走 DirectComposition，
  实测渲染器卡死时 GDI/DXGI 抓到纯白（非防截屏 API，`GetWindowDisplayAffinity=0`），
  重启客户端即恢复；OCR 零结果时该轮返回空、下轮重试，不会崩进程。
- 2x 放大后拉丁文本识别准确（selftest 精确回读）；小字号中文有轻微错字，
  已用时间戳宽松过滤、纯标点碎片过滤、selftest 归一化匹配兜底。
- 4.x 只渲染可见区消息，窗口需保持不被遮挡、流量低频（单人自用天然满足）；
  轮询间隔默认 5s。
- 合规：《微信个人帐号使用规范》2026-10-15 版 §1.2.6 字面覆盖第三方自动化，
  UI 路线不注入不碰协议、执法风险相对低但非零；仅限本人账号、文件传输助手、低频使用。
- 微信窗口收到托盘会失去主窗句柄，app 按轮询间隔自动等待恢复，不崩栈。
- 第三方「iLink/ClawBot 个人号 Bot API」经 2026-12-06 GitHub 取证为**逆向协议封装
  而非腾讯官方 API**（`tencent-weixin` 组织不存在，项目自述 reverse-engineered），
  风险等级高于 UI 自动化，本项目不采用；详见决策简报 §3.6。

## 数据源说明

- Gutenberg 搜索 OPDS 为两级目录：一级只给 `/ebooks/{id}.opds` 子目录链接，
  EPUB 稳定直链构造 `/ebooks/{id}.epub.noimages`（HEAD 200 已验）；
  流水线下载前先经 `resolve_epub_url` 拉取二级 feed、从
  `rel="http://opds-spec.org/acquisition"` 条目中核验真实 EPUB 链接（优先 noimages），
  网络/解析故障静默回退约定直链，离线 mock 与旧行为不受影响；
  一级无作者字段，author 落 `Unknown`。
- 中文馆藏（2026-12-09 接入）：Gutenberg 在线 OPDS/HTML 搜索对 CJK 关键词硬 404、
  `l1` 语言参数被静默忽略，因此中文「发现」走**随包本地索引**、「收购」仍走官方直链，
  运行期零新增依赖。索引来自官方 `pg_catalog.csv.gz`，过滤 `Type=Text` 且语言含 zh，
  当前 **443 本**（Gutendex 口径 444，差额 1 本为 #20968 有声书 Sound 类型、无 EPUB，
  已正确排除）；构建期 zhconv 生成简体别名，繁简标题与作者均可命中。
  含 CJK 字符的查询自动把 `gutenberg_zh` 插到源序最前，显式传 `sources` 不被改写。
  刷新方式：`python tools/build_zh_index.py --source catalog`（Gutendex 仅作 `--source gutendex` 备用，
  实测间歇 403/超时）。
- 镜像故障转移：主站 EPUB 直链失败时按序兜底
  `gutenberg.pglaf.org/cache/epub/{id}/pg{id}.epub` →
  `mirror.cs.odu.edu/gutenberg-epub/{id}/pg{id}.epub`，
  两镜像真机 HEAD 200、与主站三源字节数一致（#24264 = 1,151,583）；非 Gutenberg 链接不生成候选。
  桌面端 `fetch_book` 与云端 `librarian.download` 同序兜底（云端先经 http_get 同址退避重试再换镜像），
  联网测试含主站故障注入与真实镜像下载（`TestGutenbergZhLive` / `TestCloudZhLive`，默认跳过）。
- 内容红线：仅公有领域书源；ctext（Turnstile + ToS 禁爬）、微信读书/豆瓣/京东/得到
  （版权/robots/DRM）、Standard Ebooks/Feedbooks（付费墙/403）、影子图书馆均不接入
  （影子图书馆生态的合规冲突另见既有调研笔记）。

## 状态与待办

- [x] SMTP→Kindle 真实投递验证；EPUB 直推架构（三阶段，Calibre 可选）
- [x] wx_uia UIA+OCR 适配器 + app 轮询编排，**67 测试三级门禁全绿**（离线 fake 为主）
- [x] itchat 网页路线证死（官方限制页证据 `webwxnewloginpage_dump.html`）
- [x] `--selftest` 真机通过（发送→2x OCR 精确回读）；客户端 4.2.1.9→4.2.1.11 自动升级后锚点不变
- [x] **真机 E2E 通过**（`e2e_live.py`，2026-12-06）：sherlock holmes →
  Gutenberg 命中 → 311KB EPUB → SMTP 投递成功 → 微信 ✅ 回复，全自动无人工
- [x] 技能安装态验证（2026-12-07）：`~/.workbuddy/skills/kindle-librarian/` 被文件监听
  热索引（workbuddy.db `local_skills` 行，`user_invocable=1`，无需重启 WorkBuddy）；
  `librarian.py` 支持 cwd/脚本目录 `.env` 自动补载与 `--search-only` 只查模式，
  安装路径真机推书 PASS（Pride and Prejudice → Kindle，退出码 0）；
  Windows GBK 控制台 emoji 降级不崩（errors="replace"）
- [x] 渲染器卡死白屏故障定位与恢复（重启客户端；非防截屏，affinity=0）
- [x] 客户端生命周期自愈：停止自动拉起、托盘自动恢复、登出不崩进程等扫码（fake 四态测试覆盖）
- [x] 入口②邮件触发：IMAP+网易 ID 握手+发件人白名单+回执（`receiver_email`/`email_runner`）
- [x] 入口③WorkBuddy MCP：纯标准库 stdio 服务器，协议握手与 tools/list 实测通过；
  5.12.3 实测 mcp.json 自定义注册不生效，需经连接器 UI 添加（未完成）
- [x] 入口④云端 Skill：`workbuddy_cloud/` 单文件零依赖，10 条离线测试 + **真机推书 PASS**
  （sherlock holmes → The Adventures of Sherlock Holmes → Kindle，退出码 0；
  Gutenberg 间歇 SSL EOF 已加 3 次退避重试修复）
- [x] 外部验证轮次 P1/P2 全部闭环（2026-12-08）：下载 40MB 硬上限并清理半成品、
  纯符号书名回退 `book-<id>` 安全文件名、平台无关的微信拉起测试（临时 exe 注入，
  不用 skipIf 保覆盖）；自建临时目录全路径清理（send 失败保留附件可重试，
  注入 workdir 绝不删除）、二级 OPDS acquisition 链接核验、主题前缀
  `KINDLE_EMAIL_SUBJECT_PREFIX` 去微信化；门禁增至 154 测试（150 通过 / 4 跳过）
- [x] 中文书源接入（2026-12-09）：本地索引方案（443 本 Text，繁简双命中）+ CJK 自动路由 +
  双镜像故障转移（真机 200 验证，桌面端与云端同序兜底）；云端包 0.2.0 内嵌 `zh_index_data.py`，干净 venv 安装冒烟通过；
  门禁 188 测试（默认 180 通过 / 8 联网跳过；`RUN_LIVE_TESTS=1` 实跑 186 通过 / 2 集成跳过），
  `--search-only "红楼梦"/"論語"` 实测命中，故障注入下 pglaf 兜底下载字节数与主站一致
- [x] **中文书真机推 Kindle 通过（2026-12-09 22:54 +0800）**：云端执行体全流程推《紅樓夢》#24264
  （索引命中→1,151,583 字节 EPUB→SMTP_SSL，exit 0）；发件箱留存同刻邮件、主题为
  `kindle-librarian: 紅樓夢`；推送后 10 分钟收件箱与垃圾邮件零退信。个人文档为静默投递，
  设备侧到书以 Kindle / Amazon「管理我的内容和设备→个人文档」人工目视为准
- [ ] 云端 Skill 上传到 WorkBuddy 云端会话验证（脚本执行体已本地真机推书验证通过）
- [ ] 市场上架：PyPI 发包 + 连接器提交（骨架在 `marketplace/kindle-librarian/`，清单见 PUBLISHING.md）
- [ ] 最终人工确认：手机端给文件传输助手发书名（左侧入站气泡路径，与注入测试同构）
- [ ] 调研文档 HTML 化技术债仍挂起；中文/版权书源待合规方案
