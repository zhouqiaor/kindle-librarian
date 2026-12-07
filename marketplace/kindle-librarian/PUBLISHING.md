# WorkBuddy 连接器上架准备清单（kindle-librarian）

> 证据来源：本机 `~/.workbuddy/connectors-marketplace/connectors/` 已下载的官方市场包
> （632 连接器，2026-12 取证）+ app.asar 内文件名与校验逻辑字符串。未在官方开发者门户
> 实测的条目显式标注「待确认」，不臆造流程。

## 1. 已取证的包结构（本目录已按此组织）

```
kindle-librarian/
├── mcp.json            # 连接器声明：stdio + uvx --from + ${ENV} 占位
├── token-schema.json   # 凭据表单（password 字段、docUrl 获取指引）
├── skills/
│   └── kindle-librarian/
│       └── SKILL.md    # 触发词与行为约定（市场包可携带 skill，aholo-lux3d 先例）
└── PUBLISHING.md       # 本文件
```

- **stdio + Python 分发有官方先例**：`zwcad-mcp/mcp.json` 即 `command: "uvx", args: ["zwcad-mcp"]`，
  并带 `UV_DEFAULT_INDEX` 清华镜像 env；本包同构，因发行包名与 console-script 不同名，
  args 用显式 `["--from", "kindle-librarian", "kindle-librarian-mcp"]`。
- **凭据注入有官方先例**：`amazingdata-mcp/mcp.json` 用 `"AD_PASSWORD": "${AD_PASSWORD}"`，
  占位变量由 `token-schema.json` 的 fields 表单收集；password 类型字段不明文回显。
- 市场内 stdio 型仅 20/632，主流是 streamableHttp；stdio 包审核可能更关注命令可信度
  （uvx 拉取的 PyPI 包名所有权即信任根）——**待确认**审核口径。

## 2. 发布前置（按依赖顺序）

1. **PyPI 发包**：`workbuddy_cloud/` 已具备 `pyproject.toml`（零依赖；console-script
   `kindle-librarian` 与 `kindle-librarian-mcp`）。2026-12-07 已核验
   `kindle-librarian` 在 PyPI 404（未占用）、GitHub 同名仓为 0。待办：
   - 补 LICENSE 文件（pyproject 已声明 MIT）；
   - `python -m build` + twine 上传；标签化版本，市场包 args 可钉版本 `==x.y.z`。
2. **图标**：市场包同级有 `icons/` 目录约定；本包缺图标，需补（**待确认**尺寸/格式要求）。
3. **顶层清单**：app.asar 字符串显示市场根有 `marketplace.json` / `plugin.json`，
   但本机缓存是按连接器展开后的产物，提交门户生成还是作者自填——**待确认**。
4. **提交门户与资质**：连接器市场当前条目均为企业主体；个人开发者能否提交、
   是否需要实名/企业认证——**待确认**，需登录 WorkBuddy 开发者后台核实。
5. **命名与商标**：展示名建议「Kindle 公版书馆员」，描述中避免把微信/Amazon 商标
   写成本品归属；Amazon 批准发件人名单是用户侧前置，文档里说明。

## 3. 合规自查（审核与长期风险）

- [x] 书源仅 Gutenberg 公有领域；无影子图书馆、无版权书源（与项目既有裁决一致）
- [x] 零第三方依赖、零遥测端点；凭据只经用户表单注入本地 stdio 进程
- [x] 无任何硬编码密钥；静态扫描门禁（tests/test_config.py）持续兜底
- [x] 失败可解释：退出码 0/2/3/4 + 中文阶段信息；查询与投递工具分离，查询不要凭据
- [ ] 隐私政策/数据处理说明（市场若要求提交材料，**待确认**模板）
- [ ] 可用性：uvx 首次拉包在国内网络的耗时（zwcad 先例用清华镜像，已随附）

## 4. 不依赖上架的当下用法

- 本机自用：`~/.workbuddy/skills/kindle-librarian/` 已安装 prompt 型技能（2026-12-07）；
- 云端会话：上传 `workbuddy_cloud/` 两个 py 文件 + 配 secrets 即可运行，无需市场审核；
- 任何 MCP 客户端：PyPI 发布后 `uvx --from kindle-librarian kindle-librarian-mcp`，
  或当下直接 `python mcp_librarian_server.py`。
