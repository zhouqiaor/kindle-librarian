# WorkBuddy 市场上架清单（kindle-librarian）

> 2026-12-08 基于开放平台官方文档（open.workbuddy.cn/docs）与 5.12.3 客户端取证更新。
> 本机市场缓存取证：`~/.workbuddy/connectors-marketplace/`（531 连接器，stdio/uvx 先例 zwcad-mcp）。

## 0. 平台事实（已验证）

- 开放平台 https://open.workbuddy.cn ，腾讯云主体；**独立开发者可入驻**，
  个人认证材料 = 大陆二代身份证 + 实名手机号 + 邮箱 + 人脸核验（一个身份证全平台一个个人主体）。
- 个人主体可选「工具 → 信息查询 / 办公」类目，无额外资质要求。
- 流程：注册 → 资质认证 → 创建业务类型 → 完善信息与能力配置 → 提交审核 → 通过后手动发布 → 版本维护。
- 支持免费与付费资产（付费仅技能/专家，微信签约、30 天后可提现、7 天无理由退款）；本项目首版走免费。
- 联系：openworkbuddy@tencent.com；技能 zip 解析失败可邮件或加首页社群。
- 平台提供免费批量评测（10 次/日，四维打分），提交前可自测，评测结果不作发布依据。

## 1. 两条上架路径

| 维度 | 路径 A：专家 Skill（推荐首发） | 路径 B：Connector（MCP + Skill） |
|---|---|---|
| 运行形态 | 云端/本地 skill，Bash 调 `scripts/librarian.py` | stdio MCP，`uvx --from kindle-librarian kindle-librarian-mcp` |
| 前置依赖 | 无 PyPI、无公网服务 | 必须先发 PyPI（包名 kindle-librarian 实测空闲） |
| 提交物 | skill 目录 zip（SKILL.md + scripts/） | connector 目录（meta + mcp.json + icon + 可选 skill） |
| 凭据 | 云端 secrets / .env | token-schema 表单，`${VAR}` 注入 env |
| 审核门槛 | 结构解析 + 内容审核 | 同上，且 token 模式要求 minWorkbuddyVersion ≥ 4.23.0 |

## 2. 路径 A：技能市场材料清单

官方结构（/docs/skill）：

```
kindle-librarian/
├── SKILL.md          # 必须：YAML frontmatter + Markdown
├── scripts/
│   ├── librarian.py
│   ├── mcp_librarian_server.py
│   └── zh_index_data.py   # 中文公版书索引（443 本，2026-12-09 起随包，缺一中文降级）
└── references/       # 可选
```

SKILL.md frontmatter 必填：`name` / `display_name` / `display_name_en` /
`description` / `description_zh` / `description_en` / `version` / `author`；
建议补 `examples_zh` / `examples_en` 与 `allowed-tools`。

提交前必做：

- [ ] 补全 frontmatter（现仓内 SKILL.md 只有 name/description）
- [ ] 清洗本机绝对路径与 `~/.workbuddy` 路径，改相对调用 `python scripts/librarian.py`
- [ ] 正文不含任何真实凭据/邮箱（静态扫描测试持续兜底）
- [ ] zip 根目录即 skill 目录，不套外层文件夹
- [ ] `zh_index_data.py` 与 `librarian.py` 同目录打包（中文查询的本地索引，缺失只降级不报错）
- [ ] 云端会话实测：Python 3 可用、Gutenberg 443 与 SMTP 465 出站放行、secrets 注入成功；
  白名单建议同时放行镜像 `gutenberg.pglaf.org`、`mirror.cs.odu.edu`（主站故障自动兜底）

## 3. 路径 B：连接器市场材料清单

官方结构（/docs/connector）：

```
kindle-librarian/
├── connector-meta.json   # 必须：在线工具 https://open.workbuddy.cn/tools/connector-meta 导出
├── mcp.json              # 必须：仅一个 server；本仓已就绪（uvx + ${VAR} + 清华镜像）
├── icon.svg 或 icon.png  # 必须：暂缺，需制作
├── token-schema.json    # token 模式必须；本仓已就绪（title/description/fields/password/docUrl）
└── skills/kindle-librarian/SKILL.md
```

差距与动作：

- [ ] **connector-meta.json 缺失**：source=kindle-librarian（kebab-case 全局唯一），
  含 name_zh/name_en、description_zh/en、examples_zh/en、`auth_mode: "token"`、
  `minWorkbuddyVersion: "4.23.0"`（token+token-schema 全套特性的最低版本）
- [ ] **图标缺失**：icon.svg 优先，市场缓存按 id 命名（531 个图标，png/svg 混合）
- [ ] **PyPI 未发布**：本仓 `workbuddy_cloud/` 已可 `python -m build`，
  0.2.0 sdist/wheel 实测通过、干净 venv 安装通过、LICENSE 随包（PEP 639），
  wheel 含三模块 `librarian` / `mcp_librarian_server` / `zh_index_data`，
  venv 内 `kindle-librarian --search-only "红楼梦"` 实测命中；
  剩余为账号动作：PyPI 注册 + API token + `twine upload dist/*`
- [ ] 用真实凭据验证 MCP Server 连接与工具调用（审核清单强制项；本机真机推书已 PASS，提交前再取证一次）
- [ ] 审核通过后转「待发布」，需手动点发布才上架；更新改文件并递增 version 重新提审

规则红线：一个 Connector 只能选一种接入方案；mcp.json 仅读第一个 server；
stdio 的凭据注入写 env，每个 `${VAR}` 必须在 token-schema 的 fields[].key 有对应项；
任何文件不得写真实 Token/密钥。

## 4. 合规自查

- [x] 书源仅 Gutenberg 公有领域；无影子图书馆、无版权书源
- [x] 零第三方依赖、零遥测；凭据只经表单/secrets 注入，不进文件不进对话
- [x] 失败可解释：退出码 0/2/3/4 + 中文阶段信息；查询工具不要凭据，与投递工具分离
- [x] 硬编码密钥静态扫描门禁（tests/test_config.py）
- [ ] 商标措辞：展示名/描述不把 Amazon/Kindle/微信写成本品归属；
  Amazon 批准发件人名单作为用户侧前置说明
- [ ] 开发者服务协议/隐私/数据处理三份平台文件在提交账号内确认（open.workbuddy.cn/docs/developer-agreement）

## 5. 不依赖上架的当下用法

- 本机自用：`~/.workbuddy/skills/kindle-librarian/` 热索引技能（已验证 user_invocable=1）
- 云端会话：上传 workbuddy_cloud 两个 py 文件 + 配 secrets 即可运行
- 任意 MCP 客户端：PyPI 发布后 `uvx --from kindle-librarian kindle-librarian-mcp`，
  当下可直接 `python mcp_librarian_server.py`
