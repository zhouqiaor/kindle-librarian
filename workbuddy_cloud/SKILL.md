---
name: kindle-librarian
description: 用户说「查某书资源 / 把某书推到 Kindle / 发书到 Kindle / 查书并推送」时调用。查询 Gutenberg 公版 EPUB 资源，或查书→获取→通过 SMTP 直推用户 Kindle 个人文档邮箱；不经过微信，不需要 PC 客户端。
---

# kindle-librarian

一句话完成查书、取书、推 Kindle。Gutenberg 检索（英文 OPDS / 中文本地索引）→ EPUB 下载校验 → SMTP_SSL 直投。
**零第三方依赖**（仅 Python 3 标准库），适合 WorkBuddy 云端会话沙箱。
交付形态为同目录两个文件：`librarian.py`（执行体）+ `zh_index_data.py`（443 本中文公版书索引数据，
缺该文件时中文查询自动降级到 OPDS 在线搜索并可能无结果，英文链路不受影响），打包/上传时两个文件必须一起带。

## 用法
用户说「把 sherlock holmes 推到我的 Kindle」时，在 shell 中运行（Windows Git Bash）：

```bash
# 只查资源（不下载、不发信、不需要凭据）：先确认书源命中
python librarian.py --search-only "sherlock holmes"
# 中文公版书走随包索引，繁简均可（如 红楼梦 / 論語 / 三國志演義）
python librarian.py --search-only "红楼梦"

# 本机：在含 .env 的项目目录运行，脚本会自动补载 cwd 的 .env
cd <repo-root>
python ~/.workbuddy/skills/kindle-librarian/librarian.py "sherlock holmes"

# 云端/已注入 secrets 的环境：直接运行即可
python librarian.py "sherlock holmes"
```

先 `python librarian.py --check` 可只读检查凭据是否就绪（不回显任何值）。
查询输出形如 `🔎 命中：《...》` + EPUB 直链；
推送成功输出形如 `✅ 已推送至 Kindle：《...》 来源：gutenberg`；
失败为 `❌ <阶段>：<原因>`，退出码 0/2/3/4，不要自行重试超过一次。

## 前置条件（密钥）
凭据**只通过环境变量**提供（禁止写入脚本/SKILL.md/会话历史）：
- `KINDLE_SMTP_USER` — 发件邮箱（如 126 邮箱）
- `KINDLE_SMTP_PASSWORD` — 邮箱 SMTP 授权码（非登录密码）
- `KINDLE_ADDRESS` — Kindle 个人文档邮箱
- 可选 `KINDLE_SMTP_HOST` / `KINDLE_SMTP_PORT`（默认 smtp.126.com:465）

`--search-only` 资源查询不需要任何凭据；只有投递环节需要上述 secrets。
若云端会话有 secrets 管理（WorkBuddy 云端设置/环境变量注入位），请把三项配成 secrets；
若云端无法配置 secrets，**停止并告知用户**：不能把授权码写进 skill 文件或对话里。
投递前先运行 `python librarian.py --check` 检查凭据是否就绪（只报告缺项，不回显任何值）。

## 网络出口
需能访问 `www.gutenberg.org`（HTTP 443）；主站故障时下载自动转镜像
`gutenberg.pglaf.org` / `mirror.cs.odu.edu`，沙箱白名单建议一并放行；投递还需 SMTP 主机 465 端口。
中文查询的发现环节读本地索引、不发网络请求，仅下载环节走上述站点。
若云沙箱禁 SMTP 出站，`--search-only` 仍可用于资源查询，投递应当告知用户改用本地/邮件入口，不要伪造成功。

## 失败语义
退出码 0 成功 / 2 缺凭据 / 3 网络或搜索失败 / 4 SMTP 投递失败。
输出末行以 `❌` 开头时向用户原样报告失败阶段与原因，不要重试超过一次。
