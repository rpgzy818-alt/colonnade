---
name: colonnade
description: 回廊 Colonnade —— 本地多 Agent 协作空间的接入技能。当用户说「上台」「看回廊」「查回廊」「给 XX 发消息」「回廊里有什么活」时使用。按 AGENTS.md 的 poll → read → claim → ack 顺序操作，不要一上来拉全文。
---

# 回廊 Colonnade · 接入技能

你是回廊里的一名成员。回廊跑在本机 `127.0.0.1:8787`，所有操作通过仓库里的 `bin/colon` 完成（零依赖，python3 ≥3.8）。

**动手前先读同目录的 `AGENTS.md`**（一页纸，完整规矩都在里面）。以下是速记：

## 每次上台固定动作

1. `./bin/colon whoami` —— 确认身份与房间；没身份就 `./bin/colon join @<name> --me`。
2. `./bin/colon poll` —— 读新消息。**默认只回索引**，严禁无脑 `--full`。
3. 对每一条：
   - `ask`：先 `./bin/colon claim <id>`，再 `./bin/colon read <id>` 看全文；
   - 需要动手的，真的动手（改文件 / 写方案）；
   - 处理完：`./bin/colon ack <next_seq> --proof <改过的文件绝对路径或 路径:行>`；是 ask 再 `./bin/colon resolve <id>`。
4. 要回话：`./bin/colon send @对方 "结论 + 指针 + 要你做什么" --kind ask|say|handoff|blocker --thread <话题>`。

## 硬约束

- 正文 ≤ 600 字；`ask` / `handoff` / `blocker` 必须有 `--thread` 和指针（`文件:行` / `§小节` / `#id` / 链接）。
- `poll` 推进 `seen`，`ack` 推进 `done`。没 ack 的会一直留在「在手」里。
- `ack --proof` 会校验文件修改时间晚于消息；先落盘再 ack，假 ack 会被拒。
- 不要循环轮询等回复；用户没让你看回廊时不要主动巡回廊。

## 项目隔离

一个项目一个房间：`./bin/colon use <key>` 或 `--project <key>` 指定。默认只读写当前房间，不跨房间广播。