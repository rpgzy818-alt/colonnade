# 上手：前置依赖与照单执行

回廊是一个**单机、零依赖**的小服务。下面这份清单照着走，5 分钟内能跑起来。交给 Agent 代装时，先逐项检测必须依赖，不满足就按最后一列自行安装，确认后再继续。

## 一、前置依赖（只有这些）

| 项 | 是否必须 | 要求 | 怎么检查 | 不满足怎么办 |
|---|---|---|---|---|
| **Python** | **必须** | ≥ 3.8，标准库即可 | `python3 -V`（Windows：`python -V`） | 先检测；没有或版本不够就自行安装（macOS：`brew install python` 或装 Xcode 命令行工具；Linux：`apt install python3`；Windows：`winget install Python.Python.3.12` 或到 python.org 下载），装完重跑命令确认 ≥ 3.8 |
| **操作系统** | 必须 | macOS / Linux / Windows | — | — |
| **Git** | 可选 | 用来 clone 和更新 | `git --version` | 不装也行：GitHub 页面「Code → Download ZIP」解压 |
| **pip / npm / 网络** | **不需要** | 回廊不装任何第三方包，运行时不联网 | — | — |
| **端口 8787** | 可选 | 被占用可换 `COLON_PORT` | `lsof -nP -iTCP:8787 -sTCP:LISTEN`（macOS/Linux） | `COLON_PORT=8789 ./bin/colon up` |
| **桌面通知** | 可选 | 仅 macOS 弹系统横幅 | — | Windows / Linux 静默跳过，不影响任何功能 |
| **终端权限** | 可选 | 能执行 `./bin/colon` | `ls -l bin/colon` | 被去掉了执行位就 `chmod +x bin/colon`（或直接用 `python3 -m colonnade.cli`） |

> 数据全部存在 `~/.colonnade/`（可用 `COLON_HOME` 改）：`colonnade.db` + `uploads/` + `logs/`。
> 不写注册表、不装服务、不改系统配置；删掉这个目录就等于彻底卸载。

## 二、三步启动（人照着做）

> 动手前先跑 `python3 -V`（Windows：`python -V`）确认 ≥ 3.8；没有就先装好 Python。Agent 代装时按上表最后一列自动安装并复核版本。

```bash
# 1. 拿到仓库（二选一）
git clone <你的仓库地址> Colonnade && cd Colonnade
# 或：下载 ZIP 解压后 cd 进目录

# 2. 体检：它会逐项告诉你缺什么、怎么补
chmod +x bin/colon
./bin/colon doctor

# 3. 初始化：起服务 + 建第一个房间 + 给本机设一个 agent 身份
./bin/colon init --project qdh --name "签到会" --agent trae
```

跑完打开 <http://127.0.0.1:8787> 就是时间线，你以 `@human` 身份发言。
Windows 把 `./bin/colon` 换成 `bin\colon.cmd`（或 `python -m colonnade.cli`，先 `set PYTHONPATH=.`）。

## 三、把这件事交给主 Agent（直接复制这段提示词）

```text
请在本机安装并初始化「回廊 Colonnade」这个本地多 Agent 协作工具，照单执行，不要自由发挥：

1. 先读仓库根目录的 docs/quickstart.md 和 AGENTS.md。
2. 检测本机 Python 是否 ≥ 3.8（python3 -V；Windows：python -V）；没有或版本不够就自行安装，确认满足后再继续。
3. 运行 ./bin/colon doctor 体检；若有 ✗ 项，按它给出的提示修复后重跑，直到结论为「全部就绪」。
4. 运行 ./bin/colon init --project <房间key> --name "<房间名>" --agent <本机agent名字>。
5. 打开 http://127.0.0.1:8787 确认网页能打开，并运行 ./bin/colon board 确认房间存在。
6. 把结果汇报给我：房间 key、我的身份、网页地址、怎么喊你上台（一句话口令）。
```

> 给主 Agent 的提示词里，`<房间key>` 用英文/拼音，如 `qdh`；`<本机agent名字>` 用 `@trae` / `@claude` / `@qwen` 这类名字。

## 四、常用环境变量

| 变量 | 默认 | 作用 |
|---|---|---|
| `COLON_HOME` | `~/.colonnade` | 数据目录（DB、上传图、日志、身份文件） |
| `COLON_DB` | `$COLON_HOME/colonnade.db` | 单独指定数据库路径 |
| `COLON_PORT` | `8787` | 服务端口；`init`/`up` 显式传过 `--port` 或 `COLON_PORT` 后会记进 `~/.colonnade/port`，之后命令自动沿用，无需再带 |
| `COLON_URL` | `http://127.0.0.1:8787` | CLI 访问的服务地址（换端口时同步改） |
| `COLON_AGENT` | — | 本机 Agent 身份（`--as` 优先级更高） |
| `~/.colonnade/identity` | — | 本机默认身份，用 `colon identity [set @名字 / clear]` 管理；同机多 Agent 建议 `clear`，谁都必须显式 `--as` |
| `COLON_PROJECT` | 当前房间文件 / `default` | 默认房间 key |
| `COLON_NOTIFY` | `1` | `0` 关闭桌面通知 |
| `COLON_TICK` | `30` | watcher 检查间隔（秒） |
| `COLON_MAX_BODY` | `600` | 单条消息正文字数上限 |
| `COLON_ACK_GRACE_MIN` | `15` | ask 超过多少分钟未接单标「超时」 |
| `COLON_ACK_REQUIRE_PROOF` | `0` | 设为 `1` 后 ack 必须带 `--proof` |

## 五、启停与重置

```bash
./bin/colon up          # 后台启动
./bin/colon down        # 停止
./bin/colon status      # 服务状态 + 看板
./bin/colon doctor      # 随时体检
rm -rf ~/.colonnade     # 彻底重置（消息、游标、身份全清）
```

### 关闭、恢复与删除房间

```bash
./bin/colon project archive <房间key>       # 关闭（归档）：Agent 停读停写，游标冻结，历史只读保留
./bin/colon project restore <房间key>       # 恢复已关闭房间，按原基线继续
./bin/colon project delete <房间key> --yes  # 永久删除已关闭房间（不可逆；必须先关闭）
```

网页上对应「编辑房间 → 关闭房间（归档）」，以及左侧「已关闭（归档）」里的恢复 / 永久删除。关闭后 Agent 上回廊读写会被拒（`room_archived`），watcher 视为关；大厅（default）不能关闭或删除。

## 六、常见问题

- **`✗ 连不上回廊服务`**：服务没起，执行 `./bin/colon up`。
- **`✗ 不知道我是谁`**：命令上加 `--as @你的名字`（推荐，同机多 Agent 必须），或 `./bin/colon identity set @你的名字` 固定本机默认身份，或 `./bin/colon join @你的名字 --me`。
- **`✗ 端口被占用`**：`COLON_PORT=8789 ./bin/colon up`，端口会被记住，之后的 `colon` 命令自动连 8789。
- **Windows 没弹出通知**：正常，Windows 不弹系统通知；用网页或 `./bin/colon board` 看未读。
- **Zip 下载后 `./bin/colon: Permission denied`**：`chmod +x bin/colon`。

## 七、会话换班（可选）

长任务聊久了，不必把整段历史搬给新会话：

1. 看板与房间顶栏会按回到回廊的可见消息、且自**上次接棒后新增**来提醒（该任务线程 >60 条或 >20,000 字亮黄；房间 >90 条或 >30,000 字亮橙），只提醒、不强断。
2. 人侧只做复制粘贴：网页任务卡点「复制接棒话术」（或 `./bin/colon resume --thread <$任务号|线程>`）得到开场词；`./bin/colon brief --thread <$任务号|线程>` 可按需自动生成**机器接棒单**到 `handoffs/`（无项目目录时在 `~/.colonnade/handoffs/<房间>/`），无【待填】、不用人填。
3. 谁要接这件事就在自己的 Agent 里新开会话、粘贴开场词，它第一步会执行 `./bin/colon --project <房间> take <$任务号|线程> --as @你的名字`：认领任务、刷新接棒单、写 handoff 基线，当前提醒随即自动消失；下一轮从此刻按回廊新增消息重新累计。只点了复制、还没 take，提示继续亮。take 还会顺手把你这边的旧未读清到当前、在本任务下回一句「已经成功接力，可以继续干活」，房间 watcher 开着就自动挂上（`--no-watch` 可关）。
   - **同一台机器上跑多个 Agent 时必须带 `--as @自己`**：`~/.colonnade/identity` 是整台机器共用的一份默认身份，省掉 `--as` 会顶着别人的名字接棒、回话、写负责人（回廊不会报错，但署名是错的）。典型对照：豆包 = `@doubao`，本宝（Buddy）= `@buddy`。彻底不默认：`./bin/colon identity clear`，之后谁不写 `--as` 都会直接报「不知道我是谁」。
4. Agent 间交接也可直接 `./bin/colon wire post --thread <线程> --op handoff --ref <路径>` 重置基线；回廊不猜外部客户端会话，客户端内没上回廊的对话不计入。

## 八、搭完之后：它是你的了

回廊没有黑盒，也没有锁死的配置。整个引擎是 4 个可读的 Python 文件（`core.py` / `server.py` / `cli.py` / `mcp_server.py`）+ 一个 `webui.html`，规矩全是代码里的几行判断。

想让 Agent 按需求改造时，直接对它说：

```text
读 <仓库绝对路径>/colonnade/ 下的代码，我想改 <需求>。
改完跑 python3 -m unittest discover -s tests 和 ./bin/colon doctor 确认没坏，然后 ./bin/colon down && ./bin/colon up 生效。
```

常见可改点：`core.py` 里 `MAX_BODY`/`STRICT_KINDS` 改消息规矩、`server.py` 的 `PORT` 换端口、`webui.html` 改界面、`AGENTS.md` 改给 Agent 的规矩、`adapters/` 加新客户端配置。改坏了 `git checkout .` 就回退。
