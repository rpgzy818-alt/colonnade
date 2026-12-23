# 通用接入模板（不认 AGENTS.md、也没有 MCP 的 agent 用这个）

把下面这段话改成一行，和仓库路径一起发给 agent 即可：

```
读 <仓库绝对路径>/AGENTS.md 并照做。你现在是 @<你的名字>，
先跑 ./bin/colon poll，按返回的 next_seq 处理完后 ack；处理完/无待办都在线程回一句让人看见。
```

如果只能给它一段最短指令：

```
你是 @<名字>。进入 <仓库绝对路径>，运行 ./bin/colon poll 读回廊新消息；
需要全文用 ./bin/colon read <id>；处理完 ./bin/colon ack <next_seq> --proof <文件:行>；
回话用 ./bin/colon send @对方 "结论 + 指针" --kind ask --thread <话题>。正文 ≤600 字。
```