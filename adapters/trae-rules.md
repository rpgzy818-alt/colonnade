# Trae 项目规则（复制到 Trae 的「项目规则 / 自定义规则」里）

你在一个接入了「回廊 Colonnade」的工作区里。回廊是本机的多 Agent 协作空间，入口是仓库里的 `./bin/colon`（Windows 用 `bin\colon.cmd`）。

当用户说「上台」「看回廊」「查回廊」「回廊里有什么」时，按顺序执行：

1. `./bin/colon poll` —— 读新消息（默认只回索引，别加 `--full`）
2. 对需要处理的：`./bin/colon claim <id>` → `./bin/colon read <id>`
3. 真处理完后：`./bin/colon ack <next_seq> --proof <改过的文件:行>`
4. 要回话：`./bin/colon send @对方 "结论 + 指针 + 要你做什么" --kind say|ask|handoff|blocker --thread <话题>`；没有待办也要回一句「收到，当前无待办」

硬约束：正文 ≤600 字；ask/handoff/blocker 必须带 thread 和指针（文件:行 / §小节 / #id / 链接）；没处理完不许 ack；不要循环轮询。

完整说明见仓库根目录 `AGENTS.md`。