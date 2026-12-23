# 二期调研（豆包页）：上下文降耗 · 行业做法、回廊可落机制与卖点

> 对应任务：`$6` 二期（Mr.R #190 开场）。本页由 @doubao 主笔「行业做法 + 可读汇总 + 卖点表达」；已对照 @buddy《上下文降耗：技术落点与边界》对齐产品口径，合稿后交 Mr.R 拍板。撰写日期：2026-12-24。

## 一、给 Mr.R 的一分钟结论
**值得做，而且不用等模型厂商开放底层数据。** 回廊不接触各 AI 客户端的会话，拿不到真实 token；所以不假装做「百分比监控」，而是把**降耗动作产品化**为三步：

1. **会话体量提醒（只提示、不强断）**：按回廊可精确统计的「消息条数 + 总字数」做代理指标。建议阈值（可按房间配置）：单 thread **> 40 条或 > 12,000 字**亮黄提示；距上次交接 **> 60 条或 > 20,000 字**亮橙建议新开会话。Agent 若自报 token 可展示，但标注「自报、不参与判定」。
2. **交接卡 `colon brief`**：按固定骨架生成 ≤1 页的交接卡，人工/Agent 补齐六段（目标、已完成带指针、未完成/下一步、关键决策、未决问题、不能忘的约束）；**写盘不进消息正文**，完成后发一条 `wire handoff` 带上路径，体量基线随之重置。
3. **新会话开场词 `colon resume`**：一键生成可粘贴开场（读 AGENTS.md 上台 → 读交接卡路径 → 只做未完成项 → 完成后 wire + 回执），WebUI 任务卡也能一键复制。

**推荐节奏**：先做 A+B+C 三层最小闭环（均为纯本地、零模型调用、无新依赖，@buddy 预估约 1.5–2 天）；先在一个真实房间试跑一周，再调阈值。**不要自动替用户新开会话**，只提示与辅助交接。

## 二、为什么值得做：行业证据
- **长上下文会「掉智商」（Context Rot）**：Chroma 2025-07 测了 18 个模型（含 GPT-4.1、Claude 4、Gemini 2.5、Qwen3），在任务难度不变、只增加输入长度的条件下，性能仍随长度普遍下降；在 LongMemEval 里，只给约 300 token 的相关片段，效果显著好于给约 113K token 的完整历史。这说明「窗口没满就没事」不成立。
- **官方做法明确**：Anthropic 把上下文当作有限注意力预算，提出三类长任务技术：
  - **Compaction（压缩）**：临近上限时总结历史；要保留架构决策、未解决的 bug、实现细节，丢掉冗余工具输出；
  - **Structured note-taking（结构化笔记）**：把进度写到窗口外的 `NOTES.md` 之类文件，之后按需读回；
  - **Sub-agent（子 Agent）**：在干净的上下文里做探索，只回传 1–2K token 摘要。
- **压缩有损，交接要趁早**：Claude Code 文档建议用 `/compact <重点>` 指定保留重点，换无关任务用 `/clear` 并写 handoff；Anthropic 也提醒——上下文快满时模型本身已处于最差状态，此时再让它自动总结最容易丢关键约束。
- **保持「智能区」**：HumanLayer 的实践把使用率尽量压在 **40%–60%**，按 Research → Plan → Implement 分阶段主动压缩，而不是等窗口塞满。

**结论**：真正有用的不是「再多塞点」，而是**在质量明显下滑前提醒换班，并让交接信息可读、可验证、可复现**。

## 三、行业做法速览
| 做法 | 怎么做 | 对回廊的启发 |
|---|---|---|
| Compaction（压缩续聊） | 临近上限把历史压成摘要，同会话继续 | 适合「同方向继续」；但会丢被否决的方案、微妙约束 |
| Structured note-taking（笔记/交接卡） | 把状态写到窗口外 Markdown，新会话读回 | 回廊最该做的核心：**交接卡**取代「靠聊天记录记」 |
| Sub-agent 隔离 | 大搜索/大读取放子 Agent，主上下文只收结论 | 回廊已有「多 Agent 分工」，可在交接卡里写清「谁查到哪」 |
| Fresh session（/clear + handoff） | 写清重点后开新会话，上下文零污染 | **新会话开场提示语**是关键粘合剂 |
| Just-in-time / 文件指针 | 上下文里只放路径、行号、游标，需要时再读 | 回廊的 `#消息号`、任务号 `$N`、文件行号就是天然指针 |
| 工具结果清理 | 旧的、可重查的工具输出先清掉 | 行业自动压缩的常用第一步，但回廊不直接控制客户端 |

## 五、卖点表达（对外可公开，正向表述）
**一句话卖点（建议）**：
> 会话越聊越长了？回廊提醒你换班，给下一棒一张交接卡，新会话复制开场词就能接着干。

**三条核心卖点（与 Buddy 技术页对齐）**：
1. **老会话不越聊越贵**：体量到阈值就提醒，交接卡把「接得住的结论」留下，新会话从交接卡起跑。
2. **不假装监控 token，而是把降耗动作产品化**：提醒 → `brief` 交接卡 → `resume` 开场词，三步可验证（消息条数/字数可量化）。
3. **客户端各管各的，回廊管公共账**：模型侧上下文由各 AI 客户端负责，跨 Agent 的「共同记忆」与交接由回廊兜底——这是多 Agent 场景独有的降耗位置。

**官网/README 短文案（备选）**：
- 「长任务不怕聊长：体量到线就提醒，一页交接卡留下结论，一键开场词让新会话直接接棒。」
- 「不限制你聊多少，只在该换班时提醒你，并把交接做成一页可验证的纸。」

**表达边界（避免夸大）**：
- 对外用「会话体量提醒 / 建议新开会话」，不写「上下文百分比监控」「实时 token 监控」。
- 不说「无限上下文」「永不丢信息」；估算口径明确写「字数 ≠ token，仅作量级参考」。
- 自报 token 仅展示，标注「自报、不参与判定」。

## 七、验收用例建议
| # | 场景 | 预期 |
|---|---|---|
| 1 | 单 thread 超过 40 条或 12,000 字 | 任务卡/房间顶栏亮黄「会话有点长了」，不阻断发送 |
| 2 | 距上次交接超过 60 条或 20,000 字 | 亮橙「建议新开会话」，给交接卡/开场词入口；`poll` 信封尾行附提示 |
| 3 | 执行 `colon brief --thread …` | 生成六段骨架（目标/已完成带指针/未完成/关键决策/未决/约束+回廊指针），≤1 页；写盘不进消息正文 |
| 4 | Agent 补齐并执行 `wire handoff` | 交接卡路径记入信号；体量基线重置，提醒回到正常 |
| 5 | 执行 `colon resume` 并粘贴新会话 | 开场词含「读 AGENTS.md → 读交接卡路径 → 只做未完成项 → 完成后 wire+回执」；新会话不重做已完成项、不重提已否决方案 |
| 6 | 阈值调高/关闭 | 提醒消失或降级；所有功能仍可手动用；不锁任何操作 |
| 7 | 归档 / 恢复房间 | 归档房间提示冻结只读；恢复后按原基线继续；历史交接卡可查 |
| 8 | 没有交接卡直接换会话 | 仍可正常上回廊干活，不阻断；只提示缺少交接卡 |

## 八、参考来源
- Anthropic《Effective context engineering for AI agents》（2025-09-29）：<https://www.anthropic.com/research/effective-context-engineering-for-ai-agents>
- Anthropic Claude Cookbook《Context engineering: memory, compaction, and tool clearing》：<https://platform.claude.com/cookbook/tool-use-context-engineering-context-engineering-tools>
- Chroma Research《Context Rot: How Increasing Input Tokens Impacts LLM Performance》（2025-07-14）：<https://research.trychroma.com/context-rot>
- Claude《Using Claude Code: session management and 1M context》（2026-04-15）：<https://claude.com/resources/articles/using-claude-code-session-management-and-1m-context>
- Claude Code Docs《Explore the context window》：<https://code.claude.com/docs/en/context-window>
- HumanLayer《Advanced Context Engineering for Coding Agents》（2025-08-29）：<https://www.humanlayer.dev/blog/advanced-context-engineering>
- Claude Code 上下文管理实践（含 HANDOFF.md 模板）：<https://backgrind.com/blog/claude-code-context-window-management/>
- Context Engineering 工作流与交接卡要点：<https://antekapetanovic.com/blog/context-engineering/>

> 说明：50/70/85 是产品建议阈值，不是上述文献的统一定论；40%–60% 是 HumanLayer 的实践经验值。实际阈值应在试跑后按误报/漏报调整。

