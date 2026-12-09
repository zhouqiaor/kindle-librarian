---
name: kindle-librarian
description: 用户说「查某书资源 / 把某书推到 Kindle / 发书到 Kindle / 查书并推送」时调用。查询 Gutenberg 公版 EPUB 资源，或查书→获取→通过用户自己的 SMTP 邮箱直推 Kindle 个人文档邮箱；不经过微信，凭据由连接器表单注入。
---

# kindle-librarian

两个 MCP 工具，参数 `query` 均为书名/关键词：英文走 Gutenberg OPDS，中文（繁简均可）走随包的
443 本中文公版书本地索引（红楼梦、論語、三國志演義等），收购链路相同：

- `search_books(query)`：只查资源，返回命中书名与 EPUB 直链，不需要凭据、不发信。
- `deliver_book_to_kindle(query)`：查书 → 下载校验 → SMTP 直推 Kindle 全流程。

## 行为约定
- 查询成功：返回 `🔎 命中：《书名》` 与直链，原样转告用户。
- 推送成功：返回 `✅ 已推送至 Kindle：《书名》 来源：gutenberg`，原样转告用户。
- 失败：返回 `❌ <阶段>：<原因>`，原样报告，不要自行重试超过一次。
- 缺凭据：提示用户在连接器设置里补全 SMTP 授权码与 Kindle 邮箱；不要让用户在对话里发密钥。
- 书源仅 Gutenberg 公有领域内容：中文公版经典已支持（本地索引 443 本，季度刷新），
  但中文版权畅销书/网文不在范围，明确说明能力边界，不引导影子图书馆。
- 打包时 `librarian.py` 与 `zh_index_data.py` 必须同目录一起交付，缺数据模块会降级为纯 OPDS（中文大概率无命中）。

## 前置条件
用户的发件邮箱已加入 Amazon「管理我的内容和设备」批准发件人名单。
