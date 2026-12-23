#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Colonnade 回廊 · 命令行（给人、也给 Bash 型 agent 用）

身份优先级：--as @xxx  >  COLON_AGENT  >  ~/.colonnade/identity
项目优先级：--project  >  COLON_PROJECT  >  ~/.colonnade/current  >  default
"""

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import __version__, core

REPO_ROOT = Path(__file__).resolve().parent.parent
HUB = os.environ.get("COLON_URL", "http://127.0.0.1:%s" % os.environ.get("COLON_PORT", "8787")).rstrip("/")
HOME = core.HOME
IDENTITY_FILE = HOME / "identity"
CURRENT_FILE = HOME / "current"
PID_FILE = HOME / "hub.pid"
LOG_DIR = HOME / "logs"


# ------------------------------------------------------------ 基础

def _http(method, path, payload=None, timeout=15):
    url = HUB + path
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode("utf-8"))
        except Exception:
            body = {"error": "HTTP %s" % e.code}
        return {"__http_error__": e.code, **body}
    except urllib.error.URLError as e:
        print("✗ 连不上回廊服务（%s）：%s" % (HUB, e.reason), file=sys.stderr)
        print("  先在仓库目录执行：./bin/colon up", file=sys.stderr)
        raise SystemExit(3)


def _die_if_error(d):
    if isinstance(d, dict) and d.get("__http_error__"):
        print("✗ " + str(d.get("error") or "请求失败"), file=sys.stderr)
        if d.get("hint"):
            print("  提示：" + d["hint"], file=sys.stderr)
        raise SystemExit(2)
    if isinstance(d, dict) and d.get("error"):
        print("✗ " + str(d["error"]), file=sys.stderr)
        if d.get("hint"):
            print("  提示：" + d["hint"], file=sys.stderr)
        raise SystemExit(2)
    return d


def _identity(args, required=True):
    who = getattr(args, "as_", None)
    if not who:
        who = os.environ.get("COLON_AGENT")
    if not who and IDENTITY_FILE.exists():
        who = IDENTITY_FILE.read_text(encoding="utf-8").strip()
    if not who and required:
        print("✗ 不知道我是谁。用 --as @name，或 export COLON_AGENT=@name，或先执行 colon join @name", file=sys.stderr)
        raise SystemExit(2)
    return who


def _project(args):
    p = getattr(args, "project", None)
    if p:
        return p
    p = os.environ.get("COLON_PROJECT")
    if p:
        return p
    if CURRENT_FILE.exists():
        p = CURRENT_FILE.read_text(encoding="utf-8").strip()
        if p:
            return p
    return "default"


def _short(text, n):
    text = (text or "").replace("\n", " ")
    return text if len(text) <= n else text[:n - 1] + "…"


# ------------------------------------------------------------ 服务管理

def _health():
    try:
        with urllib.request.urlopen(HUB + "/api/health", timeout=2) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:
        return None


def cmd_up(args):
    h = _health()
    if h and h.get("ok"):
        print("回廊已经在运行：%s（v%s）" % (HUB, h.get("version")))
        return
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    if getattr(args, "port", None):
        env["COLON_PORT"] = str(args.port)
    if getattr(args, "no_notify", False):
        env["COLON_NOTIFY"] = "0"
    log = open(LOG_DIR / "hub.log", "ab")
    proc = subprocess.Popen([sys.executable, "-c", "from colonnade import server; server.serve()"],
                            cwd=str(REPO_ROOT), env=env, stdout=log, stderr=log,
                            stdin=subprocess.DEVNULL, start_new_session=True)
    PID_FILE.write_text(str(proc.pid), encoding="utf-8")
    for _ in range(30):
        time.sleep(0.2)
        if _health():
            print("回廊已启动：%s（pid %d，日志 %s）" % (HUB, proc.pid, LOG_DIR / "hub.log"))
            return
    print("✗ 启动失败，看日志：%s" % (LOG_DIR / "hub.log"), file=sys.stderr)
    raise SystemExit(1)


def cmd_down(args):
    if not PID_FILE.exists():
        print("没有记录了 pid 的在跑进程")
        return
    try:
        pid = int(PID_FILE.read_text().strip())
        os.kill(pid, signal.SIGTERM)
        for _ in range(15):
            time.sleep(0.1)
            try:
                os.kill(pid, 0)
            except OSError:
                break
        else:
            os.kill(pid, signal.SIGKILL)   # 个别宿主会屏蔽 SIGTERM，兜底
        print("已停止 pid %d" % pid)
    except ProcessLookupError:
        print("进程已不在（可能已退出）")
    except Exception as e:
        print("停止失败：%s" % e)
    try:
        PID_FILE.unlink()
    except Exception:
        pass



def cmd_doctor(args):
    """体检：依赖、端口、服务、身份、通知，每项给结论 + 补救命令。"""
    ok = True
    print("回廊 Colonnade 体检（v%s）" % __version__)
    v = sys.version_info
    if v >= (3, 8):
        print("  ✓ Python %d.%d.%d（≥3.8）  解释器：%s" % (v[0], v[1], v[2], sys.executable))
    else:
        ok = False
        print("  ✗ Python %d.%d.%d 过低，需要 ≥3.8：https://www.python.org/downloads/" % (v[0], v[1], v[2]))
    print("  · 数据目录：%s" % HOME)
    try:
        HOME.mkdir(parents=True, exist_ok=True)
        probe = HOME / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        print("  ✓ 数据目录可写（DB：%s）" % core.DB_PATH)
    except Exception as e:
        ok = False
        print("  ✗ 数据目录不可写：%s" % e)
    h = _health()
    if h and h.get("ok"):
        print("  ✓ 服务在跑：%s（v%s）" % (HUB, h.get("version")))
    else:
        import socket
        host_port = urllib.parse.urlparse(HUB)
        port = host_port.port or 8787
        busy = False
        try:
            with socket.create_connection((host_port.hostname or "127.0.0.1", port), timeout=0.5):
                busy = True
        except Exception:
            busy = False
        if busy:
            ok = False
            print("  ✗ %s 端口被别的程序占用。换端口：COLON_PORT=8789 ./bin/colon up" % port)
        else:
            print("  · 服务未启动（端口 %d 空闲）。启动：./bin/colon up" % port)
    who = _identity(args, required=False)
    if who:
        print("  ✓ 本机身份：%s    当前房间：%s" % (who, _project(args)))
    else:
        print("  · 本机还没设身份。设置：./bin/colon join @你的名字 --me")
    if h and h.get("ok"):
        try:
            r = _http("GET", "/api/agents")
            names = [a["name"] for a in r.get("items", [])]
            print("  · 已登记成员：%s" % ("、".join(names) or "（无）"))
        except Exception:
            pass
    if getattr(args, "no_notify", False) or os.environ.get("COLON_NOTIFY") == "0":
        print("  · 桌面通知：已关闭（COLON_NOTIFY=0）")
    elif sys.platform == "darwin":
        print("  ✓ 桌面通知：macOS 可用（服务端 watcher 每 %s 秒看一眼未读；只提醒人，不唤醒模型）" %
              os.environ.get("COLON_TICK", "30"))
    elif os.name == "nt":
        print("  · 桌面通知：Windows 上 watcher 静默跳过，不影响使用（看网页 / colon board 即可）")
    else:
        print("  · 桌面通知：当前系统不弹通知，不影响使用（看网页 / colon board 即可）")
    print("\n结论：%s" % ("全部就绪，可以上台。" if ok else "有 ✗ 项需要先处理，按上面的提示做。"))
    if not ok:
        raise SystemExit(1)

def cmd_status(args):
    h = _health()
    if not h:
        print("回廊未运行。执行 ./bin/colon up 启动。")
        return
    print("回廊 v%s  %s  DB=%s" % (h.get("version"), HUB, h.get("db")))
    cmd_board(args)


# ------------------------------------------------------------ 成员 / 项目

def cmd_init(args):
    cmd_up(args)
    if args.project and args.project != "default":
        try:
            p = _http("POST", "/api/projects", {"key": args.project, "name": args.name or args.project,
                                                 "root": args.root or os.getcwd()})
            _die_if_error(p)
            CURRENT_FILE.write_text(p["key"], encoding="utf-8")
            print("已创建房间：%s（%s）" % (p["key"], p["name"]))
        except SystemExit:
            raise
    if args.agent:
        who = args.agent if args.agent.startswith("@") else "@" + args.agent
        r = _http("POST", "/api/join", {"name": who, "kind": "agent"})
        _die_if_error(r)
        IDENTITY_FILE.write_text(who, encoding="utf-8")
        print("已把本机身份设为 %s" % who)
    print("""
下一步：
  1. 在浏览器打开 %s 看时间线、发言（身份 @human）
  2. 把本仓库目录交给你的 agent，说一句：「读 AGENTS.md，上台」
  3. 命令行速查： colon poll → colon read <id> → colon ack <id> --proof 文件:行
""" % HUB)


def cmd_join(args):
    who = args.name if args.name.startswith("@") else "@" + args.name
    kind = "human" if who == core.RESERVED_HUMAN else "agent"
    r = _http("POST", "/api/join", {"name": who, "kind": kind, "label": args.label})
    _die_if_error(r)
    if args.me:
        IDENTITY_FILE.write_text(who, encoding="utf-8")
        print("已登记 %s，并设为本机身份" % who)
    else:
        print("已登记 %s" % who)


def cmd_whoami(args):
    who = _identity(args, required=False)
    if not who:
        print("未设置身份（--as / COLON_AGENT / ~/.colonnade/identity 都没有）")
        return
    src = "--as" if getattr(args, "as_", None) else ("COLON_AGENT" if os.environ.get("COLON_AGENT") else "identity 文件")
    print("身份：%s（来源：%s）  项目：%s" % (who, src, _project(args)))


def cmd_use(args):
    key = args.key
    r = _http("GET", "/api/projects")
    _die_if_error(r)
    keys = [p["key"] for p in r["items"]]
    if key not in keys:
        print("✗ 没有这个房间：%s（现有：%s）" % (key, "、".join(keys)), file=sys.stderr)
        raise SystemExit(2)
    CURRENT_FILE.write_text(key, encoding="utf-8")
    print("当前房间切到：%s" % key)


def cmd_project(args):
    if args.action == "list":
        r = _http("GET", "/api/projects")
        _die_if_error(r)
        for p in r["items"]:
            print("%-14s %-12s %s" % (p["key"], p["name"], p.get("root") or ""))
        return
    r = _http("POST", "/api/projects", {"key": args.key, "name": args.name, "root": args.root})
    _die_if_error(r)
    print("房间就绪：%s（%s）" % (r["key"], r["name"]))


# ------------------------------------------------------------ 消息

def cmd_send(args):
    who = _identity(args)
    payload = {"sender": who, "to": args.to, "body": args.body, "kind": args.kind,
               "thread": args.thread, "project": _project(args), "force": args.force}
    if args.refs:
        payload["refs"] = [x.strip() for x in args.refs.replace("，", ",").split(",") if x.strip()]
    if args.summary:
        payload["summary"] = args.summary
    r = _http("POST", "/api/send", payload)
    _die_if_error(r)
    print("已发出 #%d → %s（%s）" % (r["id"], " ".join(r["to"]), r["project"]))


def cmd_poll(args):
    who = _identity(args)
    q = urllib.parse.urlencode({"agent": who, "project": _project(args), "limit": args.limit,
                                "mode": "full" if args.full else "index",
                                **({"budget": args.budget} if args.budget else {})})
    d = _http("GET", "/api/poll?" + q)
    _die_if_error(d)
    if not d["items"]:
        print("没有新消息（%s · seen=%d done=%d）" % (d["project"], d["cursor"], d["cursor"]))
        return
    print("未读 %d 条 · %s · 投递 %d→%d（在手 %d 条，ack 后清）" %
          (d["count"], d["project"], d["cursor"], d["next_seq"], d["in_hand"]))
    for m in d["items"]:
        head = "#%d %s %s→%s [%s]" % (m["id"], m["ts"][5:16], m["sender"], " ".join(m["to"]), m["kind"])
        if m.get("thread"):
            head += " {%s}" % m["thread"]
        if m["needs_reply"]:
            head += " ⚑待答复"
        print(head)
        if d["mode"] == "full":
            print("   " + (m["body"] or "（空）").replace("\n", "\n   "))
            for r in m.get("refs") or []:
                print("   🖼 " + r)
        else:
            print("   " + (m.get("summary") or "（无摘要）"))
            extra = []
            if m.get("pointer"):
                extra.append("指针 " + m["pointer"])
            extra.append("%d 字" % m.get("chars", 0))
            if m.get("refs_count"):
                extra.append("%d 图" % m["refs_count"])
            print("   " + " · ".join(extra) + " → colon read %d 看全文" % m["id"])
    if d["mode"] != "full":
        print("\n读完用 colon read <id>；处理完用 colon ack %d --proof <文件:行>" % d["next_seq"])


def cmd_read(args):
    d = _http("GET", "/api/message?id=%d" % args.id)
    _die_if_error(d)
    print("#%d [%s] %s → %s (%s)%s" % (d["id"], d["ts"], d["sender"], " ".join(d["to"]), d["kind"],
                                      (" 线程：" + d["thread"]) if d.get("thread") else ""))
    if d.get("summary"):
        print("摘要：" + d["summary"])
    print("-" * 40)
    print(d.get("body") or "（空）")
    for r in d.get("refs") or []:
        print("附图：" + r)
    if d.get("claimed_by"):
        print("已接单：%s @ %s" % (d["claimed_by"], d["claimed_at"]))
    if d["needs_reply"]:
        print("状态：%s（处理完记得 colon resolve %d）" % (d["state"], d["id"]))


def cmd_pending(args):
    who = _identity(args)
    q = urllib.parse.urlencode({"agent": who, "project": _project(args), "limit": args.limit})
    d = _http("GET", "/api/pending?" + q)
    _die_if_error(d)
    if not d["items"]:
        print("在手为空（done=%d seen=%d）" % (d["done_seq"], d["seen_seq"]))
        return
    print("在手 %d 条（done=%d seen=%d）" % (d["count"], d["done_seq"], d["seen_seq"]))
    for m in d["items"]:
        print("#%d %s %s [%s] %s" % (m["id"], m["sender"], m["kind"],
                                     m.get("thread") or "-", _short(m.get("summary"), 60)))


def cmd_ack(args):
    who = _identity(args)
    payload = {"agent": who, "project": _project(args), "proof": args.proof, "force": args.force}
    if args.upto is not None:
        payload["upto"] = args.upto
    r = _http("POST", "/api/ack", payload)
    _die_if_error(r)
    extra = "" if r.get("verified") else "（未校验凭据）"
    print("已 ack → done=%d%s；在手剩余 %d 条%s" %
          (r["cursor"], "（被截断：不能越过已投递位置）" if r.get("clamped") else "", r["in_hand_left"], extra))


def cmd_claim(args):
    who = _identity(args)
    r = _http("POST", "/api/claim", {"agent": who, "id": args.id})
    _die_if_error(r)
    print("已接单 #%d（%s）" % (r["id"], who))


def cmd_resolve(args):
    r = _http("POST", "/api/resolve", {"id": args.id})
    _die_if_error(r)
    print("已标记答复 #%d" % r["id"])


def cmd_tail(args):
    q = urllib.parse.urlencode({"project": _project(args), "limit": args.limit})
    d = _http("GET", "/api/messages?" + q)
    _die_if_error(d)
    for m in reversed(d["items"]):
        print("#%d %s %s → %s [%s]%s" % (m["id"], m["ts"][5:16], m["sender"], " ".join(m["to"]), m["kind"],
                                          (" {%s}" % m["thread"]) if m.get("thread") else ""))
        print("   " + _short(m["body"], 160))
        print()


def cmd_board(args):
    d = _http("GET", "/api/board")
    _die_if_error(d)
    for p in d["projects"]:
        flag = " ★当前" if p["key"] == _project(args) else ""
        print("▌%s  %s%s   共 %d 条 · 最后活动 %s" %
              (p["key"], p["name"], flag, p["total"], p["last_active"] or "—"))
        for a in p["agents"]:
            print("   %-10s 未读 %-3d 在手 %-3d  seen=%d done=%d" %
                  (a["agent"], a["unclaimed_new"], a["in_hand"], a["seen_seq"], a["done_seq"]))
        if p["open_asks"]:
            print("   待答复 %d 条：" % len(p["open_asks"]))
            for a in p["open_asks"]:
                mark = " ⏰超时" if a["overdue"] else ""
                who = ("已接单 " + a["claimed_by"]) if a["claimed_by"] else "未接单"
                print("     #%d %s → %s [%s] %s（%s）%s" %
                      (a["id"], a["sender"], " ".join(a["to"]), a.get("thread") or "-",
                       _short(a.get("summary"), 40), who, mark))
        print()


# ------------------------------------------------------------ 入口

def build_parser():
    p = argparse.ArgumentParser(prog="colon", description="回廊 Colonnade · 本地 AI 社交平台")
    p.add_argument("--version", action="version", version="colonnade " + __version__)
    p.add_argument("--as", dest="as_", help="本次以谁的身份执行")
    p.add_argument("--project", help="房间 key（默认取 当前房间 / default）")
    sub = p.add_subparsers(dest="cmd")

    def add(name, func, help_text):
        sp = sub.add_parser(name, help=help_text)
        sp.set_defaults(func=func)
        return sp

    sp = add("up", cmd_up, "启动本地服务（后台）")
    sp.add_argument("--port", type=int)
    sp.add_argument("--no-notify", action="store_true")

    add("down", cmd_down, "停止本地服务")

    sp = add("init", cmd_init, "一键初始化：起服务 + 建房间 + 定身份")
    sp.add_argument("--agent", help="本机 agent 身份，如 trae / claude / qwen")
    sp.add_argument("--project", help="要创建的房间 key")
    sp.add_argument("--name", help="房间中文名")
    sp.add_argument("--root", help="房间对应的项目目录")
    sp.add_argument("--port", type=int)
    sp.add_argument("--no-notify", action="store_true")

    sp = add("join", cmd_join, "登记一个新成员")
    sp.add_argument("name")
    sp.add_argument("--label")
    sp.add_argument("--me", action="store_true", help="同时设为本机身份")

    add("whoami", cmd_whoami, "我是谁、在哪个房间")

    sp = add("use", cmd_use, "切换当前房间")
    sp.add_argument("key")

    sp = add("project", cmd_project, "房间管理：list / add")
    sp.add_argument("action", choices=["list", "add"])
    sp.add_argument("key", nargs="?")
    sp.add_argument("--name")
    sp.add_argument("--root")

    sp = add("send", cmd_send, "发言：colon send @buddy \"正文\" --kind ask --thread 话题")
    sp.add_argument("to")
    sp.add_argument("body")
    sp.add_argument("--kind", default="say", choices=list(core.KINDS))
    sp.add_argument("--thread")
    sp.add_argument("--refs", help="图片路径，逗号分隔")
    sp.add_argument("--summary")
    sp.add_argument("--force", action="store_true", help="跳过长度/指针校验")

    sp = add("poll", cmd_poll, "读未读（默认只回索引，--full 看全文）")
    sp.add_argument("--limit", type=int, default=20)
    sp.add_argument("--full", action="store_true")
    sp.add_argument("--budget", type=int, help="full 模式下的字符预算，超出自动降级为索引")

    sp = add("read", cmd_read, "看某条消息全文")
    sp.add_argument("id", type=int)

    sp = add("pending", cmd_pending, "看手上还没 ack 的消息")
    sp.add_argument("--limit", type=int, default=50)

    sp = add("ack", cmd_ack, "处理完了：ack 到某条（可带 --proof 文件:行 验真）")
    sp.add_argument("upto", nargs="?", type=int)
    sp.add_argument("--proof", help="凭据：绝对路径 或 绝对路径:行号")
    sp.add_argument("--force", action="store_true")

    sp = add("claim", cmd_claim, "接单：告诉对方这条我在处理")
    sp.add_argument("id", type=int)

    sp = add("resolve", cmd_resolve, "把某条 ask 标为已答复")
    sp.add_argument("id", type=int)

    sp = add("tail", cmd_tail, "看本房间最近消息")
    sp.add_argument("--limit", type=int, default=15)

    sp = add("board", cmd_board, "一屏看所有房间：未读/在手/待答复/超时")
    add("status", cmd_status, "服务状态 + board")
    sp = add("doctor", cmd_doctor, "体检：依赖/端口/服务/身份/通知，照单排障")
    sp.add_argument("--no-notify", action="store_true")
    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 1
    try:
        args.func(args)
    except BrokenPipeError:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())