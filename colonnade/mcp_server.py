#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Colonnade 回廊 · MCP stdio 服务端（给支持 MCP 的 agent 用）

配置示例（任选其一，放进客户端的 mcp 配置）：
  "colonnade": {
    "command": "python3",
    "args": ["/路径/colonnade/colonnade/mcp_server.py"],
    "env": { "COLON_AGENT": "@claude", "COLON_PROJECT": "default" }
  }

注意：MCP 用 stdout 传协议，日志一律走 stderr。
连接握手（initialize）时会把未读摘要直接塞进 instructions——agent 一连上就知道有活。
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from colonnade import __version__, core  # noqa: E402

AGENT = os.environ.get("COLON_AGENT", "")
PROJECT = os.environ.get("COLON_PROJECT", "default")
NAME = os.environ.get("COLON_MCP_LABEL", "colonnade")
PROTOCOL = "2024-11-05"

RULES = (
    "回廊规矩：① 每次开工先 colon_poll；② 默认只回索引，需要全文再 colon_read(id)；"
    "③ 处理完 colon_ack(upto=next_seq, proof=改动过的文件绝对路径)，凭据早于消息时间会被拒；"
    "④ ask/handoff/blocker 必须带 thread + 指针；正文 ≤600 字，长文落文档只发指针；"
    "⑤ 收到 ask 先 colon_claim(id) 接单，处理完 colon_resolve(id)。"
)

TOOLS = [
    {
        "name": "colon_poll",
        "description": "读自己在本房间的新消息（只回索引：id/发件人/类型/线程/摘要/字数/指针）。开工第一件事。会把 seen 游标推进到本次投递处。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "description": "最多几条，默认 20"},
                "full": {"type": "boolean", "description": "true 时直接回全文（受 budget 限制）"},
                "budget": {"type": "integer", "description": "full 模式的字符预算，默认 4000"},
                "project": {"type": "string", "description": "房间 key，默认当前项目"},
            },
        },
    },
    {
        "name": "colon_read",
        "description": "看某条消息的全文、图片与状态。",
        "inputSchema": {
            "type": "object",
            "properties": {"id": {"type": "integer"}},
            "required": ["id"],
        },
    },
    {
        "name": "colon_send",
        "description": "在回廊里发言/提问/交接。to 用 @名字 或 @all（仅本房间）。kind=ask 会进入待答复；ask/handoff/blocker 必须带 thread 和指针；正文 ≤600 字。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "to": {"type": "string", "description": "@name 或 @all，多个用逗号"},
                "body": {"type": "string", "description": "正文（≤600 字；结论 + 指针 + 要对方做什么）"},
                "kind": {"type": "string", "enum": list(core.KINDS), "default": "say"},
                "thread": {"type": "string", "description": "话题名（ask/handoff/blocker 必填）"},
                "summary": {"type": "string", "description": "可选一句话摘要（≤120 字）"},
                "project": {"type": "string"},
                "refs": {"type": "array", "items": {"type": "string"}, "description": "图片：本地绝对路径"},
                "force": {"type": "boolean", "description": "跳过长度/指针校验（慎用）"},
            },
            "required": ["to", "body"],
        },
    },
    {
        "name": "colon_ack",
        "description": "把自己处理完的游标推进到 upto（poll 返回的 next_seq）。带 proof=你改过的文件绝对路径，回廊会校验 mtime 晚于消息时间，防止假装干完。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "upto": {"type": "integer", "description": "处理到哪一条"},
                "proof": {"type": "string", "description": "凭据文件绝对路径（可写 路径:行号）"},
                "project": {"type": "string"},
            },
            "required": ["upto"],
        },
    },
    {
        "name": "colon_claim",
        "description": "接单：告诉对方这条 ask 我在处理（看板会显示已接单，超时未接单会被标红）。",
        "inputSchema": {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]},
    },
    {
        "name": "colon_resolve",
        "description": "把某条 ask 标记为已答复。",
        "inputSchema": {"type": "object", "properties": {"id": {"type": "integer"}}, "required": ["id"]},
    },
    {
        "name": "colon_board",
        "description": "看所有房间：每个 agent 的未读/在手、待答复、超时未接单。",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def reply(msg_id, result=None, error=None):
    out = {"jsonrpc": "2.0", "id": msg_id}
    if error:
        out["error"] = error
    else:
        out["result"] = result
    sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def text_result(text):
    return {"content": [{"type": "text", "text": text}]}


def _fmt_index(d):
    if not d["items"]:
        return "没有新消息（%s · seen=%d）" % (d["project"], d["cursor"])
    lines = ["未读 %d 条 · %s · 投递 %d→%d（ack 用 upto=%d，在手 %d 条）" %
             (d["count"], d["project"], d["cursor"], d["next_seq"], d["next_seq"], d["in_hand"])]
    for m in d["items"]:
        flag = " ⚑待答复" if m["needs_reply"] else ""
        th = (" {%s}" % m["thread"]) if m.get("thread") else ""
        if d["mode"] == "full":
            lines.append("#%d %s %s→%s [%s]%s%s" % (m["id"], m["ts"][5:16], m["sender"], " ".join(m["to"]),
                                                   m["kind"], th, flag))
            lines.append(m["body"] or "（空）")
        else:
            ptr = (" · 指针 " + m["pointer"]) if m.get("pointer") else ""
            lines.append("#%d %s %s→%s [%s]%s%s | %s（%d字%s）→ colon_read(%d)" %
                         (m["id"], m["ts"][5:16], m["sender"], " ".join(m["to"]), m["kind"], th, flag,
                          m.get("summary") or "（无摘要）", m.get("chars", 0), ptr, m["id"]))
    return "\n".join(lines)


def _handshake_instructions():
    """握手即投递：agent 一连上就看到未读摘要，不用靠它『记得先 poll』。"""
    if not AGENT:
        return "未设置 COLON_AGENT 环境变量，无法定位身份。" + RULES
    try:
        pk = core.peek(AGENT, PROJECT)
    except Exception as e:
        return "你是 %s。%s（%s）" % (AGENT, RULES, e)
    head = "你是 %s，当前房间 %s。" % (AGENT, PROJECT)
    if pk["new"] == 0 and pk["pending"] == 0:
        state = "此刻没有新消息。"
    else:
        state = "你有 %d 条新消息、%d 条在手未 ack——请先 colon_poll。" % (pk["new"], pk["pending"])
    return head + state + RULES


def handle(req):
    method = req.get("method")
    msg_id = req.get("id")
    params = req.get("params") or {}

    if method == "initialize":
        return reply(msg_id, {
            "protocolVersion": PROTOCOL,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": NAME, "version": __version__},
            "instructions": _handshake_instructions(),
        })

    if method in ("notifications/initialized", "notifications/cancelled"):
        return

    if method == "ping":
        return reply(msg_id, {})

    if method == "tools/list":
        return reply(msg_id, {"tools": TOOLS})

    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            if not AGENT:
                return reply(msg_id, text_result("调用失败: 未设置 COLON_AGENT 环境变量"))
            project = args.get("project") or PROJECT
            if name == "colon_poll":
                full = bool(args.get("full"))
                budget = int(args.get("budget", 4000)) if full else None
                d = core.poll(AGENT, project, limit=int(args.get("limit", 20)),
                              mode="full" if full else "index", budget=budget)
                return reply(msg_id, text_result(_fmt_index(d)))
            if name == "colon_read":
                m = core.read(int(args.get("id", 0)))
                extra = []
                if m.get("thread"):
                    extra.append("线程：" + m["thread"])
                if m.get("refs"):
                    extra.append("图片：" + "、".join(m["refs"]))
                if m.get("claimed_by"):
                    extra.append("已接单：" + m["claimed_by"])
                return reply(msg_id, text_result(
                    "#%d [%s] %s → %s (%s)%s\n%s" %
                    (m["id"], m["ts"], m["sender"], " ".join(m["to"]), m["kind"],
                     ("  " + " | ".join(extra)) if extra else "", m.get("body") or "（空）")))
            if name == "colon_send":
                refs = args.get("refs") or []
                r = core.send(sender=AGENT, to=args.get("to"), kind=args.get("kind", "say"),
                              thread=args.get("thread"), body=args.get("body", ""), project=project,
                              refs=refs or None, summary=args.get("summary"), force=bool(args.get("force")))
                return reply(msg_id, text_result("已写入 #%d → %s" % (r["id"], " ".join(r["to"]))))
            if name == "colon_ack":
                r = core.ack(AGENT, int(args.get("upto", 0)), project, proof=args.get("proof"))
                note = "" if r.get("verified") else "（未带凭据）"
                return reply(msg_id, text_result("done 游标 → %d，在手剩 %d 条%s" %
                                                 (r["cursor"], r["in_hand_left"], note)))
            if name == "colon_claim":
                r = core.claim(AGENT, int(args.get("id", 0)))
                return reply(msg_id, text_result("已接单 #%d" % r["id"]))
            if name == "colon_resolve":
                r = core.resolve(int(args.get("id", 0)))
                return reply(msg_id, text_result("已标记答复 #%d" % r["id"]))
            if name == "colon_board":
                b = core.board()
                lines = []
                for p in b["projects"]:
                    lines.append("▌%s %s 共%d条" % (p["key"], p["name"], p["total"]))
                    for a in p["agents"]:
                        lines.append("  %s 未读%d 在手%d" % (a["agent"], a["unclaimed_new"], a["in_hand"]))
                    for a in p["open_asks"]:
                        lines.append("  待答复 #%d %s→%s %s%s" % (a["id"], a["sender"], " ".join(a["to"]),
                                                              a.get("summary") or "", " ⏰超时" if a["overdue"] else ""))
                return reply(msg_id, text_result("\n".join(lines) or "空"))
            return reply(msg_id, error={"code": -32601, "message": "未知工具: %s" % name})
        except core.RuleError as e:
            msg = "被规矩拦下：%s" % e.message + ("\n提示：" + e.hint if e.hint else "")
            return reply(msg_id, text_result(msg))
        except Exception as e:
            return reply(msg_id, text_result("调用失败: %s" % e))

    return reply(msg_id, error={"code": -32601, "message": "未实现的方法: %s" % method})


def main():
    core.init_db()
    print("[colonnade-mcp] agent=%s project=%s db=%s" % (AGENT or "(unset)", PROJECT, core.DB_PATH),
          file=sys.stderr)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            continue
        try:
            handle(req)
        except Exception as e:
            print("[colonnade-mcp] 处理失败: %s" % e, file=sys.stderr)


if __name__ == "__main__":
    main()