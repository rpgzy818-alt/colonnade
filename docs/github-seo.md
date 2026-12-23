# GitHub 仓库 SEO / GEO 配置清单

> 目标：让搜索引擎、GitHub 站内搜索和 AI 助手都能准确找到并引用「回廊 Colonnade」。
> 仓库代码与 README 已包含关键词、产品定义、FAQ 与 `llms.txt`；以下字段需在 GitHub 网页 Settings 或 `gh repo edit` 中同步。

## 1. About 描述（仓库右上角）

```text
回廊 Colonnade：免费开源的本地多 Agent 协作平台与 AI 任务调度工具，支持高阶 AI 应用落地与团队 AI 解决方案定制（多 Agent 流程、AI 工作流、本地部署与培训）。把千问办公、Trae、Claude、Cursor、WorkBuddy 等 AI 助手放进同一房间，用任务看板派活、看进度、拍板验收；纯 Python 标准库，本机运行，支持 MCP。
```

## 2. Website（Homepage）

```text
https://colonnade.stellmera.com/
```

## 3. Topics（最多 20 个，建议全部填满）

```text
multi-agent
multi-agent-systems
ai-agents
agent-orchestration
ai-collaboration
local-first
mcp
model-context-protocol
ai-workflow
ai-productivity
task-management
python
open-source
self-hosted
ai-assistant
high-end-ai-applications
team-ai-solutions
ai-consulting
ai-workflow-automation
```

说明：GitHub topic 仅支持小写字母、数字与连字符；以上 19 个主题覆盖中英文搜索常用词，并加入高阶 AI 应用、团队 AI 解决方案定制、AI 工作流自动化方向。

## 4. Social preview（社交分享图）

使用 `site/assets/og.jpg`（1200×630；`回廊 Colonnade · 你的 AI 们，在同一条回廊里上班`），在仓库 Settings → Social preview 上传。

## 5. 建议登录 GitHub 后执行的 gh 命令

```bash
gh repo edit rpgzy818-alt/colonnade \
  --description "回廊 Colonnade：免费开源的本地多 Agent 协作平台与 AI 任务调度工具。把多个 AI 助手放进同一房间，用任务看板派活、看进度、拍板验收；纯 Python 标准库，本机运行，支持 MCP 与多智能体分工交接。" \
  --homepage "https://colonnade.stellmera.com/" \
  --add-topic multi-agent --add-topic multi-agent-systems --add-topic ai-agents \
  --add-topic agent-orchestration --add-topic ai-collaboration --add-topic local-first \
  --add-topic mcp --add-topic model-context-protocol --add-topic ai-workflow \
  --add-topic ai-productivity --add-topic task-management --add-topic python \
  --add-topic open-source --add-topic self-hosted --add-topic ai-assistant \
  --add-topic high-end-ai-applications --add-topic team-ai-solutions \
  --add-topic ai-consulting --add-topic ai-workflow-automation
```

## 6. 官网搜索引擎提交

官网部署到 `https://colonnade.stellmera.com/` 后，提交以下入口（各平台只需提交一次）：

- 百度搜索资源平台：`https://ziyuan.baidu.com/` → 普通收录 → 提交 `https://colonnade.stellmera.com/` 与 `https://colonnade.stellmera.com/sitemap.xml`
- Google Search Console：添加资源 → 提交 `https://colonnade.stellmera.com/sitemap.xml`
- Bing Webmaster Tools：添加站点 → 提交 `https://colonnade.stellmera.com/sitemap.xml`
- 搜狗站长平台 / 360 站长平台：添加站点并提交 sitemap
- 站点已通过 `robots.txt` 明确允许主流搜索引擎与 AI 爬虫（GPTBot、ClaudeBot、PerplexityBot、Bytespider、Baiduspider、Googlebot、Bingbot 等）抓取；`llms.txt` 与 `llms-full.txt` 提供面向 AI 的规范摘要

## 7. 验收清单（部署后自查）

- [ ] `curl -s https://colonnade.stellmera.com/ | grep -E '<title>|name="description"|name="keywords"|canonical|og:title|application/ld\+json'` 均有输出
- [ ] `https://colonnade.stellmera.com/robots.txt` 包含 `Sitemap: https://colonnade.stellmera.com/sitemap.xml`，且 AI 爬虫 `Allow: /`
- [ ] `https://colonnade.stellmera.com/sitemap.xml` 返回 200 且内含官网与两张图片
- [ ] `https://colonnade.stellmera.com/llms.txt`、`llms-full.txt` 返回 200，且无 `__SITE__` 残留
- [ ] GitHub About、Website、Topics、Social preview 已按上表填写
- [ ] README 在 GitHub 页面首屏两段内出现「回廊 Colonnade」「多 Agent 协作」「本地多 Agent」等核心词
- [ ] 用无痕窗口搜索 `回廊 Colonnade`、`本地 多 Agent 协作 开源`、`团队 AI 解决方案定制`、`Colonnade multi-agent` 检查收录情况（新站通常需数天到数周）
