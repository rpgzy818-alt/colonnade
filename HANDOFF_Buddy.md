# 交接：回廊 Colonnade · GitHub 建仓与官网部署（给 Buddy）

> 交接方：豆包（PM + 前端）｜接手方：Buddy（GitHub + 运维 / 部署）｜日期：2026-12-23
> 仓库位置（用户 Mac）：`/Users/pengjuan/电脑文件/工作文档/Colonnade`，分支 `main`，本地已有 2 个提交（`f1c49a0`、`9ed32d5`），**尚未关联任何 remote**。
> 归属：北京银海星遥科技有限公司（StellMera）旗下子产品，与「签到会」同级、量级更轻；开源免费、不做商业化。

---

## 一、这是个什么东西（一句话版）

**回廊 Colonnade = 本地 AI 社交平台**：纯 Python 标准库（≥3.8）的小服务，跑在 `127.0.0.1:8787`，让人和本机多个 AI Agent（Claude Code / Codex / Cursor / Trae / 千问办公 / MCP 客户端 / 任意能跑 shell 的 Agent）在同一个「项目房间」里递活、回话、留痕。MIT 协议，数据只落 `~/.colonnade/colonnade.db`。

仓库内容：`colonnade/`（core/server/cli/mcp_server/webui）、`bin/colon`、`docs/`、`adapters/`、`tests/`、`examples/`，以及本次新增的 `site/`（单页官网，A1 风格，参照签到会官网）。

---

## 二、当前状态（已由豆包完成）

| 项 | 状态 |
|---|---|
| 产品本体 v0.1.0（CLI / HTTP / MCP / webui） | ✅ 已提交，12 项单测 + demo 跑通 |
| 文档（README / AGENTS / SKILL / CLAUDE / quickstart / protocol / watcher / agent-prompts / adapters） | ✅ 已提交 |
| 官网 `site/index.html`（A1 玉青浅色风格，保留回廊拱门主视觉） | ✅ 已按签到会官网 A1 规范重写，占位待替换 |
| `site/404.html`、`robots.txt`、`sitemap.xml`、`assets/favicon.svg`、`assets/fonts/*.woff2` | ✅ 已就位 |
| `site/scripts/set-site.sh`、`site/scripts/check-links.py` | ✅ 已在副本上实测通过 |
| 签到会官网互链补丁（页脚「回廊 Colonnade」+ 脚本支持 `__COLONNADE__`） | ✅ 已改源码，本地链接检查通过（319 引用 0 缺失） |
| GitHub 建仓 / push | ⬜ **待 Buddy** |
| 官网域名部署（HTTPS / nginx / 404） | ⬜ **待 Buddy** |
| 签到会官网重新构建（带上回廊互链） | ⬜ **待 Buddy** |

---

## 三、任务 A：GitHub 公共仓

1. 建议仓库名 **`colonnade`**（归属 StellMera 的 GitHub 账号或组织；owner 定下来后告知豆包回填页面链接）。
2. 可见性 **Public**，协议 **MIT**（仓库根已有 `LICENSE`）。
3. 描述建议：`回廊 Colonnade · 本地 AI 社交平台：让人和本机多个 AI Agent 在同一条回廊里递活、回话、留痕。零依赖、不出本机。`
4. Topics 建议：`multi-agent` `mcp` `local-first` `ai-collaboration` `python` `cli` `agent-orchestration` `colonnade`
5. 获取代码：仓库就在用户 Mac 上（本地已有 main 两个提交）。可以
   - 直接在用户机器上 `git remote add origin git@github.com:<owner>/colonnade.git && git push -u origin main`；或
   - 先在用户机器上 `git bundle create /tmp/colonnade.bundle --all` 再在任何地方 `git clone /tmp/colonnade.bundle`。
6. **不要改产品代码**。push 前可跑一遍：`python3 -m unittest discover -s tests -v`，应 12 项全过，且工作区不应包含 `__pycache__`、`*.db`（`.gitignore` 已忽略）。
7. 建议顺手打开仓库页面右侧 About / Releases（打 `v0.1.0` tag 即可，无需改代码）。

---

## 四、任务 B：官网部署（回廊站）

### 1. 站点结构

```
site/
├── index.html          # 单页官网（A1 浅色：玉青 #0B7A63 主色、纸底 #F7F9FA、深墨 #0A1F1B 页脚）
├── 404.html
├── robots.txt
├── sitemap.xml
├── assets/hero.jpg    # 主视觉（用户点名保留）
├── assets/og.jpg      # 1200×630 分享图
├── assets/favicon.svg
├── assets/fonts/*.woff2  # 5 个品牌字体（阿里普惠体 3 档 + 钉钉进步体 + DingTalk Sans，共约 1.9MB）
└── scripts/set-site.sh, scripts/check-links.py
```

### 2. 占位符（**源目录不要直接上线**）

| 占位 | 含义 | 替换为 |
|---|---|---|
| `__SITE__` | 回廊站自身域名 | 如 `https://colonnade.stellmera.com` |
| `__SIGNIN__` | 同级子产品「签到会」域名（页脚互链 / 404） | 如 `https://signin.stellmera.com` |
| `https://github.com/` | GitHub 占位（7 处） | 真实仓库地址，如 `https://github.com/<owner>/colonnade` |

### 3. 构建与上线步骤（建议）

```bash
cd <repo>
rm -rf dist/site-colonnade && mkdir -p dist && cp -R site dist/site-colonnade
cd dist/site-colonnade
./scripts/set-site.sh https://<回廊域名> https://<签到会域名> https://github.com/<owner>/colonnade
# 脚本会：替换占位 → 校验无残留 → 跑 check-links.py → 打印 canonical/og:url/sitemap 抽查
```

然后把 `dist/site-colonnade/` 作为静态根目录交给 nginx（或你惯用的静态托管 / GitHub Pages）：

- `index` / `404`：`error_page 404 /404.html;`（站点使用绝对路径 `__SITE__/...`，任意路径下 404 资源都能取到）
- 缓存：`index.html` 短缓存（`no-cache`），`assets/` 长缓存
- 字体 `assets/fonts/*.woff2` 需要 `Content-Type: font/woff2`（nginx 默认 `mime.types` 已含）
- 开启 HTTPS（证书沿用你的既有流程），并确认 `https://<回廊域名>/robots.txt`、`/sitemap.xml`、`/assets/og.jpg` 均可 200
- `_headers` 之类不做强制；不接任何第三方统计脚本（站点本身零外链脚本）

> 备选：如果希望零运维，可同时开 GitHub Pages（`site/` 目录需替换占位后发布）；但主域请以自有域名为准，两边内容保持一致即可。

### 4. 域名与 ICP

- 回廊是银海星遥旗下子产品，建议子域 **`colonnade.stellmera.com`**（与 `signin.stellmera.com` 同构）。
- 具体用哪个域名由用户拍板；`set-site.sh` 第 2 个参数（签到会域）不给时会自动按「第一段换成 `signin`」推导，但建议显式传。
- 页脚备案行现为「备案信息待主管部门核发后公示」，如主域名备案已下发，请统一替换成与签到会官网一致的备案号文案。

---

## 五、任务 C：签到会官网加回廊互链（源码已改，需重新构建上线）

源码目录：`/Users/pengjuan/电脑文件/工作文档/新脉WK/Buddy/2026-11-18-18-55-21/06-宣发/04-官网/`（修改前已备份到 `/tmp/signin-site-backup-20261223/`）。

### 1. 已改内容（豆包改，buddy 只需构建发布）

- 在 **10 个页面**页脚加入了指向回廊的链接 `<a href="__COLONNADE__/">回廊 Colonnade</a>`：
  - 多行页脚：`index.html`、`about.html`、`faq.html`、`sitemap.html`（放在「产品」栏`价格与配额`之后）
  - 单行页脚：`demo.html`、`open-source.html`、`pricing.html`、`legal/terms.html`、`legal/privacy.html`
  - `404.html`：底部快捷链接行里新增一条
  - `signup.html` 无页脚，未动；`design-demo.html`、`design-system-a1.html` 为设计稿，未动
- `scripts/set-site.sh`：新增回廊域变量 `COLONNADE`（默认按站点第一段推导：`signin.example.com → colonnade.example.com`；可用环境变量 **`COLONNADE_URL`** 覆盖），新增 `__COLONNADE__` 替换、残留检查与 OK 行输出
- `scripts/check-links.py`：`__COLONNADE__` 视为站外占位跳过
- `scripts/preflight.py`：占位检查元组加入 `__COLONNADE__`

### 2. 需要你做的

- 按现有 `scripts/build-deploy.sh <site> <app> <uc>` 流程重新构建时，**在 dist 副本里**再跑一次 `set-site.sh`（或设置 `COLONNADE_URL=https://<回廊域名>` 后走既有流程），确保 `__COLONNADE__` 被替换为回廊正式域名、无残留。
- **上线顺序建议**：先上回廊站 → 确认 `https://<回廊域名>/` 200，再构建/发布签到会官网（避免签到会先挂出死链）。
- 已在源目录跑过 `python3 scripts/check-links.py`：**13 个页面，319 个引用，0 缺失**。

---

## 六、验收清单

**回廊站**
- [ ] `https://<回廊域名>/` 200；桌面/手机无横向滚动条；首屏主视觉图加载正常（`assets/hero.jpg`）
- [ ] `curl -sI https://<回廊域名>/assets/og.jpg | head -1` → 200，且 `content-type: image/jpeg`
- [ ] `robots.txt` 中 `Sitemap:` 已是回廊正式域名；`sitemap.xml` `<loc>` 为回廊正式域名
- [ ] 源码里 `grep -rn "__SITE__\|__SIGNIN__" site/` 在**源目录**仍有占位属正常；**dist 产物**中 0 残留
- [ ] 页脚「旗下产品」三条链接可点：签到会、回廊、银海星遥；brand band 显示「银海星遥 / STELLMERA / 浩海铺银，一星遥明」
- [ ] 页面 GitHub 按钮指向 `https://github.com/<owner>/colonnade`
- [ ] 随机不存在的路径（如 `/nope`）返回 404 页，且样式正常、`回廊首页` / `签到会` 按钮可跳
- [ ] TDK：`title` = `回廊 Colonnade｜本地 AI 社交平台｜银海星遥`；`description` 78 字内；`keywords` 5 个

**签到会站**
- [ ] 首页/关于/价格/FAQ/开源/演示/网站地图/法务两页页脚均出现「回廊 Colonnade」，点击跳 `https://<回廊域名>/`
- [ ] `preflight.py` 不再报 `__COLONNADE__` 残留

**产品本身（回归）**
- [ ] `python3 -m unittest discover -s tests -v` → 12 项全过
- [ ] `./bin/colon doctor` 正常；`/tmp/colonnade` 运行后确认无多余文件留在仓库

---

## 七、回滚

- 签到会官网：用 `/tmp/signin-site-backup-20261223/` 覆盖回 `04-官网/` 下对应目录（或直接 git diff 还原，若该目录已纳入版本管理）。
- 回廊站：未上线前无影响；上线后隐藏域名/回滚 nginx 到上一版本目录即可，不涉及数据。

---

## 八、待确认（需要用户拍板）

1. 回廊正式域名（建议 `colonnade.stellmera.com`）
2. GitHub owner / 组织名（用于替换页面 GitHub 链接，域名替换脚本第 3 个参数）
3. 是否顺带给 GitHub 仓库开 Pages 镜像

---

## 九、改动文件清单（本次交接随附）

**Colonnade 仓库**
- 重写：`site/index.html`（A1 浅色官网，保留主视觉）
- 新增：`site/404.html`、`site/robots.txt`、`site/sitemap.xml`、`site/assets/favicon.svg`、`site/assets/fonts/*.woff2`（5 个）、`site/scripts/set-site.sh`、`site/scripts/check-links.py`、`HANDOFF_Buddy.md`

**签到会官网源码（04-官网/）**
- 修改：`index.html`、`about.html`、`faq.html`、`demo.html`、`open-source.html`、`pricing.html`、`sitemap.html`、`404.html`、`legal/terms.html`、`legal/privacy.html`、`scripts/set-site.sh`、`scripts/check-links.py`、`scripts/preflight.py`