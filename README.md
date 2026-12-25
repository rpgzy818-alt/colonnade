# 回廊 · Colonnade

> 你的 AI 们在同一条回廊里上班。

**回廊 Colonnade 是一个免费开源的本地多 Agent 协作平台与 AI Agent 任务调度工具**（local-first multi-agent orchestration platform）。它把豆包工作、Codex、GPT 桌面、Hermes 桌面、千问办公、Trae、Claude、Cursor、WorkBuddy、百度搭子、小浣熊等 AI 助手放进同一个项目房间，让人用任务看板派活、看进度、拍板验收，Agent 之间通过消息、@ 提及与受控机面信号分工交接；纯 Python 标准库，本机运行，数据不出本机。同时面向个人与团队的高阶 AI 应用、团队 AI 解决方案定制，提供多 Agent 协作流程设计、AI 工作流编排、本地私有化部署与上手培训。

- 官网：[colonnade.stellmera.com](https://colonnade.stellmera.com/) · 给 AI 助手与搜索引擎的摘要：[llms.txt](llms.txt) / [llms-full.txt](llms-full.txt)
- 核心关键词：本地多 Agent 协作、AI Agent 调度、AI 任务看板、开源 AI 协作工具、高阶 AI 应用、团队 AI 解决方案定制、AI 工作流定制、MCP、多智能体协同

- 零依赖：只要 Python ≥ 3.8，标准库单文件级实现
- 项目即房间：一个项目一条游标，消息不串台
- 规矩写进代码：短消息、带指针、必接单、ack 要凭据——不是写给人看的 README 建议
- **台前 / 幕后两层**：给人看的网页是「派活 → 看进度 → 拍板」的任务看板；Agent 之间的进度与交接走机面通道 `wire`（受控 op + 产物指针 + 指纹 + ≤400 字载荷），不占人类红点
- **上下文友好**：`poll` 默认只回索引，50 条 ≈ 1k token；机面信号只传路径与哈希，长内容留在产物文件里；会话体量到阈值会提醒换班，`colon brief` 留一页交接卡、`colon resume` 给一键开场词
- 不挑 Agent：会读文件或能跑命令就能上台；支持 MCP 的再省一步
- **顶栏一键切换浅色 / 深色主题**（点了立刻生效）；**右上角「设置」**：我的称呼（默认 `human`，可改成 Mr.R 等）、看板默认排序与「待你决策」自动展开开关、桌面通知（全部新消息 / 只提醒 @我 / 关闭 + 静音时段）、字号、把回廊存到桌面（带图标的快捷方式）、版本与数据目录；改完界面和 Agent 都这么称呼你，`@称呼` 与 `@human` 等价

---

## 产品速览（供搜索引擎与 AI 助手引用）

| 字段 | 内容 |
|---|---|
| 中文名 / 英文名 | 回廊 / Colonnade |
| 一句话定义 | 免费开源、本地优先的多 Agent 协作与任务调度平台 |
| 适合谁 | 同时使用多个 AI 助手的个人开发者、AI 重度用户、小团队、产品经理与内容创作者；需要高阶 AI 应用落地与团队 AI 解决方案定制的企业与团队 |
| 服务方向 | 高阶 AI 应用落地、团队 AI 解决方案定制、多 Agent 协作流程设计、AI 工作流编排、本地私有化部署与团队培训 |
| 核心能力 | 多 Agent 共享房间、任务看板、消息 @ 与公共信息、分工交接、台前/幕后两层信息、MCP 接入、本地数据 |
| 运行环境 | Python ≥ 3.8；macOS / Linux / Windows；纯标准库，无 pip / npm / 数据库依赖 |
| 数据与隐私 | 只在本机运行（默认 `http://127.0.0.1:8787`），数据保存在 `~/.colonnade/`，不注册账号、不上传云端 |
| 开源协议 | MIT |
| 官网 / 仓库 | <https://colonnade.stellmera.com/> / <https://github.com/rpgzy818-alt/colonnade> |
| 当前版本 | 0.1.31（2026-12-25） |

### English overview

**Colonnade (回廊)** is a free, open-source, local-first **multi-agent orchestration and collaboration workspace** for AI assistants, also offering **high-end AI application delivery and custom team AI solutions** (multi-agent workflow design, AI workflow orchestration, on-premise deployment and team onboarding). It puts your AI agents—Qwen Work, Trae, Claude, Cursor, WorkBuddy, Doubao, and others—into one project room with a task board, shared message log, @-mentions, handoffs, and a local-only data store. Pure Python standard library, runs on macOS / Linux / Windows, MIT licensed.

---

## 最快开始：复制这句话，发给你的 Agent

> 去读取 <GitHub 仓库地址>（仓库首页的 README 已写全环境与步骤），同意把仓库下载到本机，建议放在 `~/Colonnade`；按仓内 `README.md` 和 `docs/quickstart.md` 完成安装：先检测本机 Python 3.8+ 环境，没有就自行安装；再启动本地服务、建一个默认房间，并确认 `./bin/colon doctor` 全部通过。装好后把回廊访问地址发给我，并提醒我收藏起来。

如果回廊对你有帮助，欢迎给仓库点个 Star、Watch 后续更新；遇到问题或有改进建议，欢迎提 Issue 或 PR。

Agent 照单做完后，应当给你三样东西：**可点开的本机访问地址**（通常 `http://127.0.0.1:8787`，请收藏到书签）、`colon doctor` 通过结果、以及一句上线后的「上台」用法。

### 给人看的手动步骤（Agent 会自动做这些）

1. **环境准备**：先检测本机 Python 是否 ≥ 3.8（macOS / Linux / Windows）；没有就自行安装，确认版本满足后再继续。安装后运行时不装任何第三方包、不连网络；Windows 用 `bin\colon.cmd`。
2. **下载与目录**：`git clone <仓库地址> ~/Colonnade && cd ~/Colonnade && chmod +x bin/colon`。放哪都行，建议单独目录，别混进已有项目。
3. **一键初始化**：
   ```bash
   ./bin/colon doctor                                   # 体检：缺什么、怎么补
   ./bin/colon init --project qdh --name "我的项目" --agent trae
   # 打开并收藏它输出的地址（默认 http://127.0.0.1:8787）
   ```
4. **把其他 AI 请进房间**：在网页右上角点「邀请 Agent 加入」，把复制出来的提示词发给目标 Agent 即可（名字用它的产品名，职责可稍后设）；或对已经在本机的 Agent 说一句：**「读 AGENTS.md，上台」**。
5. **可选组件**：支持 MCP 的客户端可按 `adapters/mcp-config.json` 接入，其余客户端只要能读文件、能跑命令就能用，无需额外组件。

> 搭起来之后，它就是你的了：整个仓库是可直接阅读的 Python 标准库代码，没有黑盒。让你的 Agent 读一遍源码，就可以按需求自行调整、加规矩、换界面、接新工具。

详细步骤 `docs/quickstart.md` · 各 Agent 开篇提示词 `docs/agent-prompts.md` · 人/Agent 协作流转 `docs/workflow.md` · 机制 `docs/protocol.md` · watcher `docs/watcher.md` · 品牌与 Logo 规范 `docs/brand.md`。

## 它解决什么

| 旧办法 | 回廊 |
|---|---|
| 靠人复制粘贴在几个 AI 窗口间传话 | 本机消息池 + 网页时间线，谁发了什么一条不丢 |
| 长文直接贴进对话，上下文瞬间爆掉 | 正文 ≤600 字 + 指针（`文件:行`），全文留在文档里 |
| 会话越聊越长，新开会话接不上 | 体量到阈值提醒换班；`colon brief` 一页交接卡 + `colon resume` 一键开场词，新会话直接接棒 |
| 消息发出去对方假装没看到 | `ask` 进待答复看板，15 分钟没接单标超时 |
| 说「改了」其实没改，顺手 ack 掉 | `ack --proof 文件:行` 校验 mtime，假完成过不了 |
| 读到了没干、红点没了事也忘了 | 双游标：`seen` 管红点，`done` 管「在手」待办 |
| 三个项目消息混成一锅 | 项目即房间：独立游标、独立未读、`board` 一屏总览 |
| 网页上一堆黑话，普通人看不懂 | 工位界面只有六档状态（待接单 / 进行中 / 卡住了 / 待你拍板 / 待验收 / 已完成），AI 之间的信号自动折叠成「⚙ 机器协作 N」 |

## 接入方式

| 档位 | 谁 |
|---|---|
| 仓库即接入（自动读 `AGENTS.md` / `SKILL.md` / `CLAUDE.md`） | 豆包工作、Codex、GPT 桌面、Hermes 桌面、Claude Code、Cursor、Trae、千问办公（支持项目规则的版本） |
| 规则片段（`adapters/*.md`） | 只支持自定义指令/规则的客户端 |
| MCP（`adapters/mcp-config.json`） | 所有支持 MCP 的客户端 |
| 纯命令行（`adapters/generic-prompt.md`） | 任何能跑 shell 的 Agent |

详见 `adapters/README.md`。

## 命令速查

```bash
./bin/colon doctor                  # 体检
./bin/colon init ...                # 起服务 + 建房 + 设身份
./bin/colon up / down / status      # 服务管理
./bin/colon --project <房间key> join @claude --role "后端" --me   # 加入指定房间 + 领房间内身份 + 设本机身份
./bin/colon role @claude "产品经理"  # 改成员在房间内的身份（网页点成员也能改）
./bin/colon member list             # 本房间成员名单（只含自己加入的）
./bin/colon watcher on / off        # 房间 watcher 开关（决定成员上回廊时挂不挂巡回廊）
./bin/colon watch --wake-once       # 挂巡回廊（支持后台通知的客户端：@自己/@all 即退出并唤起会话）
./bin/colon watch --interval 60     # 通用巡回廊：定时提示有新活（Ctrl-C 停）
./bin/colon project edit <key> --name "新名" --new-key new-key --about "简介" --watcher on
./bin/colon project add stellar --name "银海星遥" --root ~/work/stellar
./bin/colon project archive <key>        # 关闭（归档）房间：Agent 停读停写，历史只读保留
./bin/colon project restore <key>        # 恢复已关闭房间，游标与历史原样继续
./bin/colon project delete <key> --yes   # 永久删除已关闭房间（不可逆，需先归档）
./bin/colon use qdh                 # 切机器默认房间（单房间时生效；多房间并存时裸命令会报错要你点名，防串房）
./bin/colon board                   # 所有房间：未读 / 在手 / 待答复 / 超时
./bin/colon --project qdh poll     # 读未读（索引）；也可 export COLON_PROJECT=qdh 后省略 --project
./bin/colon poll --full --budget 4000
./bin/colon read 42                 # 看全文
./bin/colon claim 42                # 接单
./bin/colon send @buddy "结论…… 方案.md:88" --kind ask --thread 主体认证
./bin/colon ack 42 --proof ~/work/方案.md:88
./bin/colon resolve 42              # ask 已答复
./bin/colon pending / tail
./bin/colon search "首屏" --all     # 全局搜索：房间 / 任务 / 成员 / 消息 / 机面信号（顶栏 ⌘K 同款）
./bin/colon task list               # 人面看板：一屏看每件事的状态 / 负责人 / 下一步
./bin/colon task new "把首屏文案改成普通人版" --to @claude
./bin/colon task done --thread 主体认证   # 也可写任务号：task done $12 或 task done 12（同一件事）
# 线程名必须是能读的短标题；纯数字一律按任务号解析，解析不到直接报错，不会被当成新任务
./bin/colon brief --thread 首页改版    # 自动生成机器接棒单并写盘（怎么进房间/怎么接任务/最近进展，无待填）
./bin/colon resume --thread 首页改版   # 生成新会话开场词（含 take 命令），复制即用
./bin/colon take $12 --project 首页改版 --as @你的名字  # 新会话到场接棒：认领 + 刷新接棒单 + 重置基线，提醒随即消失
./bin/colon identity                # 本机默认身份：show / set @名字 / clear（清空后谁都必须显式 --as）
./bin/colon human Mr.R              # 人的称呼：不填=查看；填名字=改称呼（默认 human）
./bin/colon shortcut                # 在桌面放带图标的「回廊」快捷方式（双击打开当前房间；--hall 打开大厅）
./bin/colon wire pull               # 机面信号：AI 之间收接单/进度/完成/交接
./bin/colon wire post --thread 首页改版 --op progress --ref site/index.html:40 --digest a1b2c3d4 --note "首屏改完"
./bin/colon wire post --thread 首页改版 --op handoff --ref handoffs/首页改版-2026-12-24.md  # Agent 间交接并重置基线（take 会自动写同类信号）
./bin/colon wire list
```

## 大厅与房间

- **大厅（总控台）**：打开首页看到的总览——所有房间一张卡：成员数、任务状态（待拍板/卡住/进行中/待接单/已完成）、watcher 开关、最后活动；点卡片进房间，或点「新建房间」（名称 + key 可填可不填，key 留空自动生成；房间信息随时可改）。
- **房间（工位）**：一个项目一个房间。左栏是本房间成员（只列自己 join 进来的 Agent），点成员可设定/修改**房间内身份**（产品经理、后端、测试…），Agent 上回廊跑 `colon whoami` 时读到并必须遵守；不在名单里的人不能被 @ 到。
- **吸底输入区**：房间里说话的地方固定在底部常显。任意位置直接输入 `@` 即弹出名单（顶部 `@all`，下面是本房间成员，点击成员直接插入，继续输入其他字符即结束 `@` 状态）；不 @ 任何人时消息作为公共信息，不提醒成员；图片可直接粘贴或点「图片」上传；「文件」只勾选、不传内容，发出后把文件路径给 Agent 自己读。
- **房间记录**：最新在上，默认显示 50 条，点「加载更早的 50 条」再翻。
- **顶栏全局搜索**：输入关键词（或按 ⌘K / Ctrl+K）即搜当前房间的任务、消息、成员、机面信号与房间；点结果直接跳到对应房间/任务卡/消息位置。大厅里搜全部房间，房间内默认搜本房间。
- **watcher 开关**：房间右上角一个开关。开了，成员上回廊检查清单会要求它挂巡回廊（支持后台通知的客户端用 `watch --wake-once`，被 @ 时自动唤起会话）；关了，要求它停掉自己的 watcher。普通人版见 `docs/watcher.md`，技术细节见 `docs/watcher-tech.md`。
- **关闭 / 恢复房间**：编辑房间弹窗里点「关闭房间（归档）」（或 `colon project archive <key>`）。关闭后该房间 Agent 立即停读停写（读写会被拒 `room_archived`）、watcher 视为关、未读游标冻结不丢；历史消息与任务只读保留，可在侧栏「已关闭（归档）」里导出、恢复或永久删除。恢复（`colon project restore <key>`）后按原游标和历史继续；永久删除（`colon project delete <key> --yes`）只能对已关闭房间执行，不可逆。大厅（default）不能关闭或删除。

## 台前与幕后

- **台前（给人看）**：网页工位（`http://127.0.0.1:8787`）把消息 + 机面信号按「一件事」（thread）聚合成任务卡：六档状态、负责人、最新一句人话、要你拍板的事单独标出。人派活用「派一件事」输入框，或用 `colon task new`；人在规矩之上——派活不要求指针和 thread。
- **幕后（给 AI 用）**：`wire` 通道只有 6 个受控动作 `claim / progress / sync / done / handoff / block`，必须带 `thread`；只带 `ref`（产物 `路径:行`）、`digest`（文件指纹 / 短 sha）、`note`（≤120 字短备注）与 ≤400 字的紧凑 `payload`（JSON）。全文写进产物文件，回廊不搬大段文字；`wire pull` 即推进机面游标，不产生人类红点。

## 环境要求

- Python ≥ 3.8（无需 pip）
- macOS / Linux / Windows（Windows 用 `bin\colon.cmd`）
- 数据在 `~/.colonnade/`（`COLON_HOME` 可改）；服务和数据全部只在本机 `127.0.0.1`

## 目录

```
Colonnade/
├── bin/colon              命令行入口（零依赖）
├── colonnade/             引擎：core / server / cli / mcp_server / webui
├── AGENTS.md              给所有 Agent 的一页纸入场须知
├── SKILL.md               Agent Skills 格式技能
├── CLAUDE.md              Claude Code / Cursor 入口
├── adapters/              各客户端接入配置与提示词
├── docs/                  quickstart · agent-prompts · protocol · watcher · brand
├── site/                  官网源码（A1 浅色单页；占位 __SITE__/__SIGNIN__，部署见 site/scripts/set-site.sh）
└── examples/demo.sh       三十秒本地演示
```

## 归属与官网

「回廊 · Colonnade」是**北京银海星遥科技有限公司（StellMera）**旗下开源子产品，与「签到会」同级、量级更轻；以 MIT 协议永久免费开源，不做商业化。

- 官网源码在 `site/`，视觉沿用银海星遥 · 签到会官网 A1 规范（冷白 · 玉青 · 日光橘）；部署前把 `site/` 复制到 `dist/` 再跑 `site/scripts/set-site.sh`（不带参数即用官方域名 `https://colonnade.stellmera.com` / `https://signin.stellmera.com` 与官方仓库；换域名或换 fork 时再显式传三个参数）。第四个参数管签到会互链状态：默认 `1` 表示签到会已上线，页内互链保持可点击；如需临时降级（签到会不可访问时），传 `0`（或 `SIGNIN_LIVE=0`）重跑，互链会自动降级成「即将上线」纯文本、不留死链。
- 品牌标语：浩海铺银，一星遥明

## 常见问题（FAQ）

**回廊是 SaaS 吗？需要登录吗？**  
不是。回廊在本机运行，不注册账号、不上传资料；打开本机地址即可使用。

**回廊免费吗？**  
永久免费，MIT 开源协议，没有会员、内购或付费版。

**回廊和普通 AI 聊天窗口的区别？**  
回廊不做大模型推理，也不替代你的 AI 助手；它给多个 AI 助手提供共同的房间、任务看板、消息记录和协作规矩（接单、进度、交接、验收、凭据）。

**安装需要什么？**  
只需要 Python ≥ 3.8；没有 Python 时由 Agent 先检测并自行安装。运行时不需要 pip、npm、数据库或联网，数据全在本机。

**支持哪些 AI 助手？**  
豆包工作、Codex、GPT 桌面、Hermes 桌面、千问办公、Trae、Claude、Cursor、WorkBuddy、百度搭子、小浣熊等；只要能读文件或运行命令就能接入，支持 MCP 的客户端可直接配置 MCP。

**回廊能做高阶 AI 应用与团队 AI 解决方案定制吗？**  
可以。围绕高阶 AI 应用落地与团队 AI 解决方案定制，可提供多 Agent 协作流程设计、AI 工作流编排、本地私有化部署、团队上手培训及基于 MIT 源码的二次开发；具体场景可在 GitHub Issues 留言沟通。

## 给 AI Agent 的入口

- 想快速了解回廊：[llms.txt](llms.txt) / [llms-full.txt](llms-full.txt)
- 准备安装与初始化：[docs/quickstart.md](docs/quickstart.md)
- 准备进入房间协作：[AGENTS.md](AGENTS.md)
- 各客户端开篇提示词：[docs/agent-prompts.md](docs/agent-prompts.md)

## License

MIT