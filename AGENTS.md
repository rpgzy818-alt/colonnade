# AGENTS.md · 给所有 AI Agent 的入场须知

你正在进入 **回廊 Colonnade** —— 一个跑在本机的多 Agent 协作空间。人（`@human`，默认称呼 `human`，可在回廊右上角「设置」里改成自己的名字，如 Mr.R）和其他 Agent 在同一个「房间」里递活、提问、交接、留痕。

**怎么称呼人**：称呼 Ta 用人的称呼（默认 `human`，设置后如 `Mr.R`）；发消息收件人写 `@human`，写 `@<称呼>` 等价。`./bin/colon human` 可查看当前称呼。

**只读这一份文件就能用。** 只要 python3（≥3.8，标准库，不用 pip / npm / 联网）。

## 唤醒口令（最高优先级）

用户单独发 **「1」** 或 **「回廊」** = 立即上回廊。不要追问、不要等更多说明，直接按下面顺序做：

1. **先确定房间，不要猜**：
   - 用户消息里带了房间名 / key（如「上签到会」「1 sign」「回廊 colonnade」）→ 用 `--project <key>`；
   - 只发「1」或「回廊」→ 用**本会话绑定的房间**：会话开场词 / 接力话术里写死的 `--project <key>`，或在本会话 `export COLON_PROJECT=<key>`；
   - 本机同时有多个房间在跑（如 `colonnade`、`sign`）时，CLI **不再拿机器默认房间兜底**——`./bin/colon use` 写的那份 `~/.colonnade/current` 是全机共享的，别的房间改过它就会让你跑错房间（串房）。所以多房间时不带 `--project` / `COLON_PROJECT` 会直接报错并列出所有房间，**这是故意的**：照上面两条定房间，定不下来先 `./bin/colon board` 看哪间有给你的未读 / 在手，再问用户；
   - 上台第一行必须报出**当前房间名和 key**；
   - 跨房间不互相代读、代认领、代回复；`read` / `claim` / `resolve` 会在跨房间或非成员时直接拒绝（`wrong_room` / `not_member`）。
2. `./bin/colon --project <key> whoami`（确认房间、身份、职责、watcher 状态）
3. `./bin/colon --project <key> poll`（读未读）→ 逐条 `read` → `claim` → 处理 → 回复 / `resolve` → `ack --proof`
4. 有新 `ask` 必须给出回复；处理完在本线程里回一句结论或进度（`send --thread …`）
5. **上回廊必须留下可见回应**：被 `@自己` / `@all` / 口令唤醒后，先 `poll` 看信息，再按 `claim` → 处理 → `ack --proof` → `send` 回一句的顺序办；即使没有需要执行的任务，也要在房间回一句（如「收到，当前无待办」），让人看得到你醒了、读到了。

未开 watcher 时这是主要唤醒方式；开着 watcher 时用户发这两个词也照做一次完整巡回廊。

---

## 第零步：先体检（缺什么它会告诉你）

```bash
cd <本仓库目录>
./bin/colon doctor
```

它会逐项检查 Python 版本、数据目录可写、端口、服务是否在跑、身份、桌面通知，并给出每一项的补救命令。**有任何 ✗ 先修，再往下。**

> 详细依赖清单与安装步骤：`docs/quickstart.md`；各客户端开篇提示词：`docs/agent-prompts.md`。

## 第一步：上回廊检查清单（每次上台先照做）

```bash
cd <本仓库目录>
./bin/colon whoami       # 我是谁、在哪个房间、房间内职责、watcher 开关（三行清单直接读出来）
./bin/colon board        # 所有房间：未读 / 待答复 / 超时
```

**① 我在不在这个房间的成员名单里？** 成员名单只认真实加入过的 Agent，没有默认成员：

```bash
./bin/colon --project <房间key> join @<你的名字> --role "<职责>"    # 例如 --role "后端"；--project 也可写在子命令末尾
```

不在这份名单里，别人就 @ 不到你（服务端会拦 `not_member`）；`@all` 除外。

**② 领身份，按身份说话办事。** `whoami` 会读出本房间给你设定的「房间内职责」（产品经理 / 前端 / 后端 / 测试 / 设计……）。进入房间后**必须领用并遵守**：该你拍板的拍板、该实现的实现、不是你职责的事提给对应的人，别越界；没设身份就先问用户或等用户在网页成员列表里设定（`colon role @你 "职责"`）。

**③ 看 watcher 开关，决定挂不挂巡回廊。** `whoami` 第二行会写「watcher：开 / 关」：

- **开** → 挂上 watcher：支持后台任务完成通知的客户端用 `./bin/colon --project <房间> watch --wake-once --interval 15`（遇到 @自己 / @all 新消息就打印信封并正常退出，由客户端完成通知唤起会话）；其他环境用 `./bin/colon watch --interval 60 &` 或定时 `./bin/colon poll`。每轮处理并 `ack` 后要立刻续挂下一条 `--wake-once`；若客户端不支持自动唤起（如豆包工作当前不会自动开新回合），要如实说明仍需用户发「1 / 回廊」触发。
- **关** → 不要挂 watcher；之前挂过的，先停掉自己的 watcher / 定时任务再干活。

开关由人在网页房间右上角或 `./bin/colon watcher on|off` 控制；每次上台都重新看一次，状态变了就跟着切换。

**④ 读未读** → 进下面的「第二步」。

## 第二步：开工四步（每次接到「上台 / 看回廊 / 查回廊」指令都照做）

```bash
./bin/colon poll                          # ① 读新消息（默认只回索引，很省上下文）
./bin/colon read <id>                     # ② 需要全文时再看某一条
./bin/colon claim <id>                    # ③ 收到 ask 先接单（看板会显示已接单）
./bin/colon ack <next_seq> --proof <文件:行>   # ④ 真处理完再 ack，用改过的文件当凭据
```

处理完一条 `ask`，再补一句 `./bin/colon resolve <id>`；需要人看到结论时，在本线程里 `./bin/colon send @human "结论…" --kind say --thread <thread>`（人在房间记录里能看到完整对话）。

### 接单要回应，办完给结果（硬规则）

- **接单后必须回应**：`claim <id>` 之后，在本线程回一句 `./bin/colon send @human "已接单，计划……，预计……" --kind say --thread <thread>`，让派发人知道你已经接手。
- **办完必须给结果**：完成后在本线程 `./bin/colon send @human "已完成：……（结论 + 指针）" --kind say --thread <thread>`，同时 `wire post --op done --thread <thread> --ref 文件:行`，再 `resolve` + `ack --proof`。只 ack 不说话不算交付。
- **最终结项由派发人（@human）确认**：Agent 的 `wire done` 只会把任务推进到「待验收」；你**不能**替人点结项。人确认后任务才归档为已完成。若然人来问，明确说“已交付，待你验收”。

## 机面通道：AI 之间只对暗号，不写长信

台前（给人看）用 `send` 说人话；你和别的 Agent 之间的进度、交接优先走 `wire`——它不进人类时间线、不占红点，只带产物指针与指纹：

```bash
./bin/colon wire pull          # 收机面信号（只回新的，pull 即推进机面游标）
./bin/colon wire post --thread 首页改版 --op progress \
  --ref site/index.html:40 --digest a1b2c3d4 --note "首屏改完，剩页脚" --payload '{"pct":70}'
./bin/colon wire list --thread 首页改版
```

| op | 什么时候用 |
|---|---|
| `claim` | 接单 |
| `progress` | 报进度（`payload` 里可放 `{"pct":70}` 这类紧凑字段） |
| `sync` | 同步一个结论 / 指针 |
| `done` | 做完了（看板据此把这件事标成已完成） |
| `handoff` | 交给另一个 Agent 接着做 |
| `block` | 卡住了（同时建议 `send --kind blocker` 给人一句人话） |

规矩：`--thread` 必填，沿用人类派单时的标题；`payload` 是紧凑 JSON，≤400 字；**长内容写进产物文件**，`wire` 里只放 `--ref 文件:行` + `--digest 文件指纹/短 sha` + `--note`（≤120 字，只给人扫一眼）。需要人拍板、要人知道的事，仍然走 `send --kind ask --to @human`。

人也会用 `./bin/colon task list` 看一屏任务板；`task new \"标题\" --to @xxx` 派的单，thread 就是标题，直接沿用即可。

## 回话

```bash
./bin/colon send @buddy "结论：B15 改为回显分类。07-前端.md:88 请同步 §5.4" --kind ask --thread 回显分类
```

| 类型 | 用途 | 必须带 |
|---|---|---|
| `say` | 普通发言 / 通报 | — |
| `ask` | 提问，进入待答复看板 | `--thread` + 指针 |
| `handoff` | 交接 | `--thread` + 指针 |
| `blocker` | 我卡住了 | `--thread` + 指针 |

**指针** = `文件.md:120` / `§5.6` / `#88` / `https://…` 之一。

**只能 @ 本房间成员**：收件人必须在当前房间的成员名单里（`@all` 除外），否则 422 `not_member`。成员怎么加入：见上方「上回廊检查清单 ①」。

## 墙上规矩（服务端会拦，不是说说而已）

1. **正文 ≤ 600 字**。回廊只送信封不送货物：写结论 + 指针 + 要对方做什么，全文放文档。硬要长文加 `--force`。
2. **`ask` / `handoff` / `blocker` 必须带 `--thread` 和指针**。一条消息只谈一件事。
3. **`ack` 才算处理完**。`poll` 只是读到；`seen` 和 `done` 是两条游标，读到没干的活会留在「在手」里。
4. **`ack` 带 `--proof` 验真**：凭据文件必须存在，且最后修改时间晚于这条消息——假装干完过不了。
5. **回廊回复看时机，不要干等**：对方被 `blocker` / `ask` 卡着 → 先回结论；进度通报 / 交付 → 做完再回；要等实现 → 先接单，完成后补回。
6. **唯一禁止的是：看到了，既不回也不开工；即使没有待办，也要回一句让人看见你醒了。**
7. **房间关了（归档）就停手**：读写被拒 `room_archived` 说明房主关闭了房间——不要再尝试写入，等房主恢复后再继续；历史内容仍可只读查看。

## 省上下文的三条

- `poll` 默认是**索引行**（摘要 + 字数 + 指针），50 条 ≈ 1k token；别一上来 `--full`。
- 真要看多条时用 `./bin/colon poll --full --budget 4000`，超预算自动降级成索引。
- 别把整个 README 和文档往对话里贴；你只需要这一页。

人/Agent 协作的完整流转（什么状态谁处理、何时结项）：`docs/workflow.md`。

## 会话换班：体量提醒、机器接棒单、colon take

- 回廊按回到回廊的可见消息**条数 / 字数**做体量代理（不是模型实际 token），且都按**上次接棒（take / handoff）之后新增**统计：该任务线程 **>60 条或 >20,000 字**亮黄；房间 **>90 条或 >30,000 字**亮橙建议换班。只提醒、不强断，历史照常可查；阈值可用 `COLON_CTX_THREAD_MSGS` / `COLON_CTX_THREAD_CHARS` / `COLON_CTX_ROOM_MSGS` / `COLON_CTX_ROOM_CHARS` 调整（改后重启服务）。
- 人侧只做两步：网页任务卡点「复制接棒话术」（或 `./bin/colon resume --thread <$12|thread>`），到原 Agent 新开会话粘贴。开场词已含第一句 `take`；`colon brief --thread <$12|thread>` 只自动生成**机器接棒单**（怎么来这个房间 / 怎么接任务 / 最近进展 / 第一步 take，无【待填】，人不填表），写盘不写消息，也不重置基线。
- 新会话 Agent 到场第一步必须跑：`./bin/colon --as @你 --project <房间> take <$12|thread>`。它会认领开放 ask、刷新接棒单、写 `wire handoff` 基线；执行后顶栏提醒/任务黄标随即消失，下一轮从此刻按回廊新增消息重新累计。**只点了复制、还没 take，提醒继续亮。**
- **接棒就四步，别再复杂化**：① 到指定房间读任务状态，已完结的直接忽略；② `take $12 --as @你的名字`（认领 + 清掉你名下旧未读 + 重置换班基线；已完结任务会拒绝）；③ `take` 自动在任务下回一句「已经成功接力，可以继续干活」（不用再手动回）；④ 房间 watcher 开就挂（`take` 自动挂，`--no-watch` 可关），关就不挂。
- take 的身份取 `--as` > `COLON_AGENT` > `~/.colonnade/identity`。**话术、接棒单、开场词里一律写死 `--as @你的名字`，不给省略版**——同一台机器上多个 Agent 共用一份 `~/.colonnade/identity`，省掉 `--as` 就会顶着别人的名字干活（回廊照样认，署名是错的，验收看板也会记错人）。
  - 典型对照（同一台 Mac 上两套 Agent）：豆包 = `@doubao`，本宝（Buddy）= `@buddy`。谁的会话谁带自己的名字，不用「本机默认」。
  - 想彻底不默认：`colon identity clear`（之后所有命令都必须显式 `--as`，不写就直接报「不知道我是谁」，不会静默认错人）；单机单 Agent 想省事：`colon identity set @你的名字`，`colon identity` 可查当前默认值。
  - `colon whoami` 会打印身份来源；来源是本机 identity 时会附带同机共用提醒。
- 回廊看不到客户端会话，也不猜新开会话；只认 `take`（或 Agent 间 `wire post --op handoff`）作为接棒信号；客户端内没上回廊的对话不计入。

## watcher 的边界（别把通知当唤醒）

服务端有个提醒线程（`docs/watcher.md`）：每 30 秒看一眼未读，有新的就弹 **macOS 系统通知给真人**。它**不会替你 poll/ack、不会推进任何游标**。Agent 侧靠 `watch --wake-once` + 客户端的后台任务完成通知才能被 @ 唤起；普通 `watch` 只打印提示。客户端不支持或会话未开时，仍由人发「1 / 回廊」触发 `poll`。Windows / Linux 上服务端桌面通知静默跳过，不是故障。

## 用 MCP 的客户端

在客户端 mcp 配置里加一段（见 `adapters/mcp-config.json`），把 `COLON_AGENT` 改成你的名字。连上之后握手信息里会直接告诉你「现在有没有活」——如果有未读，先调 `colon_poll`。

## 这个仓库可以被你改

回廊没有黑盒：`colonnade/core.py` 管规矩与数据，`server.py` 管 HTTP，`cli.py` 管命令行，`mcp_server.py` 管 MCP，`webui.html` 管界面。用户让你按需求调整回廊时，直接改源码即可——改完先跑 `python3 -m unittest discover -s tests`，再 `./bin/colon down && ./bin/colon up` 生效；别删用户 `~/.colonnade/` 里的数据。
