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
HUB = os.environ.get("COLON_URL", "http://127.0.0.1:%s" % (os.environ.get("COLON_PORT") or core.saved_port() or "8787")).rstrip("/")
HOME = core.HOME
IDENTITY_FILE = HOME / "identity"
CURRENT_FILE = HOME / "current"
PID_FILE = HOME / "hub.pid"
LOG_DIR = HOME / "logs"


# ------------------------------------------------------------ 基础

_HUMAN_NAME_CACHE = None


def _human_name(refresh=False):
    """人在回廊里的称呼（默认 human）；服务暂时连不上就退回默认，不打断命令。"""
    global _HUMAN_NAME_CACHE
    if _HUMAN_NAME_CACHE is None or refresh:
        try:
            d = _http("GET", "/api/settings", quiet=True)
            _HUMAN_NAME_CACHE = (d or {}).get("human_name") or "human"
        except Exception:
            _HUMAN_NAME_CACHE = "human"
    return _HUMAN_NAME_CACHE


def _disp(who):
    """展示用称呼：@human 显示成自定义称呼（默认 human），Agent 原样。"""
    return _human_name() if who == core.RESERVED_HUMAN else who


def _to_label(to):
    """消息收件人展示：空收件人代表公共信息。"""
    return " ".join(_disp(x) for x in (to or [])) or "公共信息"

def _http(method, path, payload=None, timeout=15, quiet=False):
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
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        if quiet:
            # 给 watcher 用：服务暂时不在（重启 / 停服）不退出，交给调用方等下一轮
            return {"__down__": True, "reason": str(getattr(e, "reason", e))}
        print("✗ 连不上回廊服务（%s）：%s" % (HUB, getattr(e, "reason", e)), file=sys.stderr)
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


def _identity_source(args):
    """本次署名从哪来：--as / COLON_AGENT / identity 文件 / 无。"""
    if getattr(args, "as_", None):
        return "--as"
    if os.environ.get("COLON_AGENT"):
        return "COLON_AGENT"
    if IDENTITY_FILE.exists() and IDENTITY_FILE.read_text(encoding="utf-8").strip():
        return "本机 identity"
    return ""


def _identity(args, required=True):
    who = getattr(args, "as_", None)
    if not who:
        who = os.environ.get("COLON_AGENT")
    if not who and IDENTITY_FILE.exists():
        who = IDENTITY_FILE.read_text(encoding="utf-8").strip()
    if not who and required:
        print("✗ 不知道我是谁。带上 --as @你的名字（同机多 Agent 一律显式署名），\n"
              "  或 export COLON_AGENT=@你的名字，或固定本机身份：colon identity set @你的名字",
              file=sys.stderr)
        raise SystemExit(2)
    return who


def _task_actor(args):
    """派单/收尾/催办的署名：显式 --as 或 COLON_AGENT 记为 Agent；没显式署名一律记人类（不读本机 identity，避免冒名）。"""
    who = (getattr(args, "as_", None) or os.environ.get("COLON_AGENT") or "").strip()
    if not who:
        return core.RESERVED_HUMAN
    return who if who.startswith("@") else "@" + who


def _explicit_project(args):
    """本次调用里人/Agent 亲口点名的房间：--project 或 COLON_PROJECT；没有就是 None。"""
    return getattr(args, "project", None) or os.environ.get("COLON_PROJECT") or None


def _active_rooms():
    """本机真正在用的房间（有消息的，不含空大厅），拿不到就返回 []。"""
    try:
        d = _http("GET", "/api/board", quiet=True)
    except SystemExit:
        return []
    if not isinstance(d, dict) or d.get("__down__") or d.get("error") or d.get("__http_error__"):
        return []
    return [p for p in (d.get("projects") or []) if (p.get("total") or 0) > 0]


def _project(args, lenient=False):
    """这次命令说的是哪个房间。

    优先级：--project / COLON_PROJECT ＞ 本机唯一活跃房间 ＞ ~/.colonnade/current ＞ default。
    多房间并存时**不再拿机器默认（current 文件）兜底**：那是全机共享的一份，
    A 房间会话里 `colon use` 过的结果会让 B 房间的裸命令悄悄跑到 A 房间（串房）。
    此时要么写 --project <房间>，要么在本会话 export COLON_PROJECT=<房间>。
    """
    p = _explicit_project(args)
    if p:
        return p
    cur = ""
    if CURRENT_FILE.exists():
        cur = CURRENT_FILE.read_text(encoding="utf-8").strip()
    keys = [r["key"] for r in _active_rooms()]
    if len(keys) > 1:
        if lenient:
            return cur if cur in keys else keys[0]
        rooms = "、".join(keys)
        if cur in keys:
            print("✗ 没指定房间：本机有 %d 个房间在跑（%s），机器默认是「%s」——多房间并存时默认不算数（会串房）。"
                  % (len(keys), rooms, cur), file=sys.stderr)
        else:
            print("✗ 没指定房间：本机有 %d 个房间在跑（%s）。" % (len(keys), rooms), file=sys.stderr)
        print("  写 --project <房间>，或在本会话里 export COLON_PROJECT=<房间>；拿不准人在哪个房间就跟人确认。",
              file=sys.stderr)
        raise SystemExit(2)
    if cur and (not keys or cur in keys):
        return cur
    if len(keys) == 1:
        return keys[0]
    return "default"


def _short(text, n):
    text = (text or "").replace("\n", " ")
    return text if len(text) <= n else text[:n - 1] + "…"


# ------------------------------------------------------------ 服务管理

def _health():
    """只认自家服务：端口上若是别的服务（例如老的回廊服务），不能当成回廊已在运行。"""
    try:
        with urllib.request.urlopen(HUB + "/api/health", timeout=2) as r:
            d = json.loads(r.read().decode("utf-8"))
        return d if isinstance(d, dict) and d.get("name") == "colonnade" else None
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
        try:
            (core.HOME / "port").write_text(str(args.port), encoding="utf-8")
        except OSError:
            pass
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
        _cur = _explicit_project(args) or (_project(args, lenient=True))
        print("  ✓ 本机身份：%s    当前房间：%s" % (who, _cur))
    else:
        print("  · 本机还没设身份。设置：./bin/colon join @你的名字 --me，或 ./bin/colon identity set @你的名字")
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
    proj = _project(args) if (getattr(args, "project", None) or getattr(args, "room", False)) else None
    r = _http("POST", "/api/join", {"name": who, "kind": kind, "label": args.label,
                                    "project": proj, "role": getattr(args, "role", None)})
    _die_if_error(r)
    if args.me:
        IDENTITY_FILE.write_text(who, encoding="utf-8")
    bits = ["已登记 %s" % who]
    if args.me:
        bits.append("设为本机身份")
    if proj:
        bits.append("加入房间 %s%s" % (proj, ("（身份：" + args.role + "）") if getattr(args, "role", None) else ""))
    print("，".join(bits))
    if proj:
        _print_checklist(args, proj, who)


def _room_brief(args, proj):
    r = _http("GET", "/api/room?key=" + urllib.parse.quote(proj))
    if isinstance(r, dict) and r.get("key"):
        return r
    return None


def _print_checklist(args, proj, who=None):
    """上回廊检查清单：身份 / 房间内职责 / watcher 状态 / 未读。"""
    room = _room_brief(args, proj)
    if not room:
        return
    me = who or _identity(args, required=False)
    role = ""
    for m in room.get("members") or []:
        if m["agent"] == me:
            role = m.get("role") or ""
    key = room["key"]
    print("上回廊检查清单（%s · %s）" % (room["name"], key))
    print("  0. 本次会话只处理这间房：下面的命令都带 --project %s（或先 export COLON_PROJECT=%s）；别把别的房间的消息带进来" % (key, key))
    print("  1. 身份：%s%s" % (me or "未设置", ("　房间内职责：" + role + "（进入即按此身份说话办事）") if role else "　房间内职责：未设定（先按用户当次指令办事；可在成员列表「管理」设置，或运行 colon role %s \"你的职责\" 补充）" % (me or "@你的名字")))
    hn = _human_name()
    if hn.lower() == "human":
        print("     · 房间里的人：human（默认称呼；发消息收件人写 @human）")
    else:
        print("     · 房间里的人：%s（称呼 Ta 用「%s」；发消息收件人写 @human，写 @%s 也等价）" % (hn, hn, hn))
    if room.get("watcher"):
        print("  2. watcher：开 → 支持后台任务完成通知的客户端挂 `./bin/colon --project %s watch --wake-once --interval 15`（@自己 / @all 即退出并唤起会话）；其他环境用 `./bin/colon --project %s watch --interval 60` 或定时 `colon --project %s poll`" % (key, key, key))
    else:
        print("  2. watcher：关 → 不要挂 watcher；如果你之前挂过，先停掉自己的 watcher / 定时任务")
    print("  3. 读未读：`./bin/colon --project %s poll` → 逐条 `read` / `claim` → 办完 `ack --proof`；机面信号 `./bin/colon --project %s wire pull`" % (key, key))
    print("  4. 必回一句：处理完在本线程 `send` 结论 / 进度；即使没有待办也要回一句「收到，当前无待办」，让人看到你已响应")


def cmd_search(args):
    qs = {"q": args.query}
    if getattr(args, "all_rooms", False):
        qs["project"] = "all"
    elif getattr(args, "project", None):
        qs["project"] = args.project
    d = _http("GET", "/api/search?" + urllib.parse.urlencode(qs))
    _die_if_error(d)
    if not d.get("total"):
        print("没有找到含「%s」的内容" % args.query); return
    marks = {"rooms": "房间", "tasks": "任务", "messages": "消息", "wire": "机面", "members": "成员"}
    for k in ("rooms", "tasks", "members", "messages", "wire"):
        rows = d.get(k) or []
        if not rows:
            continue
        print("── %s（%d）" % (marks[k], len(rows)))
        for r in rows:
            if k == "rooms":
                print("  %s  %s  %s" % (r["key"], r["name"], (r.get("about") or "")[:40]))
            elif k == "tasks":
                print("  [%s] %s · %s  → %s  %s" % (r["project"], r["title"], r["status"], r.get("owner") or "—", r.get("next") or ""))
            elif k == "members":
                print("  %s  %s  @ %s" % (r["agent"], r.get("role") or "未设身份", r["project"]))
            elif k == "messages":
                print("  [%s] #%s %s %s：%s" % (r["project"], r["id"], (r["ts"] or "")[5:16], _disp(r["sender"]), r["snippet"]))
            elif k == "wire":
                print("  [%s] @%s %s [%s] %s %s" % (r["project"], r["ts"][5:16], r["thread"], r["op"], r.get("ref") or "", r.get("note") or ""))


def cmd_identity(args):
    """本机默认身份：show / set @名字 / clear（清空后谁都必须显式 --as）。"""
    cur = IDENTITY_FILE.read_text(encoding="utf-8").strip() if IDENTITY_FILE.exists() else ""
    action = getattr(args, "action", None)
    if not action:
        print("本机默认身份：%s（%s）" % (cur or "未设置（谁都必须带 --as）", IDENTITY_FILE))
        return
    if action == "clear":
        if IDENTITY_FILE.exists():
            IDENTITY_FILE.write_text("", encoding="utf-8")
        print("已清空本机默认身份：之后所有命令都要显式署名（--as @你的名字 / export COLON_AGENT=@你的名字）")
        return
    who = (getattr(args, "who", "") or "").strip()
    if not who.startswith("@"):
        who = "@" + who
    if len(who) < 2:
        print("用法：colon identity set @你的名字", file=sys.stderr)
        raise SystemExit(2)
    HOME.mkdir(parents=True, exist_ok=True)
    IDENTITY_FILE.write_text(who, encoding="utf-8")
    print("本机默认身份已设为 %s（单机单 Agent 才建议这么做；同机多 Agent 请用 colon identity clear）" % who)


def cmd_human(args):
    """查看/设置人在回廊里的称呼：colon human（查看）｜colon human Mr.R（改称呼；留空或写 human 恢复默认）。"""
    name = getattr(args, "name", None)
    if name is None:
        d = _http("GET", "/api/settings")
        _die_if_error(d)
        print("人在回廊的称呼：%s（默认 human；技术标识仍是 @human，写 @%s 也能叫到）" % (d.get("human_name"), d.get("human_name")))
        return
    r = _http("POST", "/api/settings", {"human_name": name})
    _die_if_error(r)
    _human_name(refresh=True)
    print("已把人在回廊的称呼设为：%s（@%s 现在等价于 @human）" % (r["human_name"], r["human_name"]))


def cmd_shortcut(args):
    """在桌面生成/更新「回廊」快捷方式：colon shortcut（双击打开当前房间；--hall 打开大厅）。"""
    proj = "" if getattr(args, "hall", False) else _project(args)
    r = _http("POST", "/api/shortcut", {"project": proj})
    _die_if_error(r)
    print("已放到桌面：%s\n双击会打开：%s" % (r.get("path"), r.get("url")))


def cmd_whoami(args):
    who = _identity(args, required=False)
    if not who:
        print("未设置身份（--as / COLON_AGENT / ~/.colonnade/identity 都没有）")
        return
    src = "--as" if getattr(args, "as_", None) else ("COLON_AGENT" if os.environ.get("COLON_AGENT") else "identity 文件")
    proj = _project(args)
    print("身份：%s（来源：%s）  项目：%s" % (who, src, proj))
    if src == "identity 文件":
        print("  同机共用提醒：%s 是这台机器的默认身份（~/.colonnade/identity）。同一台机器上有多个 Agent 时，"
              "别人必须带 --as @自己，否则会记到 %s 名下；想让谁都不默认署名，运行 colon identity clear。" % (who, who))
    _print_checklist(args, proj, who)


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
        r = _http("GET", "/api/hall")
        _die_if_error(r)
        for p in r["rooms"]:
            print("%-14s %-14s 成员 %-2d watcher %s%s  %s" % (
                p["key"], p["name"], p["members"], "开" if p["watcher"] else "关",
                " [已归档]" if p.get("archived") else "", p.get("root") or ""))
        return
    if args.action == "archive":
        if not args.key:
            print("用法：colon project archive <key>", file=sys.stderr)
            raise SystemExit(2)
        actor = _identity(args, required=False) or core.RESERVED_HUMAN
        r = _http("POST", "/api/room/archive", {"key": args.key, "actor": actor})
        _die_if_error(r)
        print("已关闭（归档）：%s（%s）" % (r["key"], r.get("archived_at") or ""))
        return
    if args.action == "restore":
        if not args.key:
            print("用法：colon project restore <key>", file=sys.stderr)
            raise SystemExit(2)
        r = _http("POST", "/api/room/reopen", {"key": args.key})
        _die_if_error(r)
        print("已恢复：%s" % r["key"])
        return
    if args.action == "delete":
        if not args.key or not getattr(args, "yes", False):
            print("用法：colon project delete <key> --yes（永久删除不可逆；仅已归档房间可删）", file=sys.stderr)
            raise SystemExit(2)
        r = _http("POST", "/api/room/delete", {"key": args.key, "confirm": True})
        _die_if_error(r)
        print("已永久删除：%s" % r["key"])
        return
    if args.action == "export":
        if not args.key:
            print("用法：colon project export <key> [--out 文件.md]", file=sys.stderr)
            raise SystemExit(2)
        r = _http("GET", "/api/room/export?" + urllib.parse.urlencode({"key": args.key}))
        _die_if_error(r)
        out = getattr(args, "out", None)
        if out:
            with open(out, "w", encoding="utf-8") as f:
                f.write(r["markdown"])
            print("已导出：%s（%s，%s 条消息 / %s 条协作信号；不含图片与附件）" %
                  (out, r["filename"], r["messages"], r["wires"]))
        else:
            print(r["markdown"])
        return
    if args.action == "edit":
        payload = {"key": args.key, "name": args.name, "new_key": getattr(args, "new_key", None),
                   "root": args.root, "about": getattr(args, "about", None)}
        if getattr(args, "watcher", None) is not None:
            payload["watcher"] = args.watcher == "on"
        r = _http("POST", "/api/room/update", payload)
        _die_if_error(r)
        print("房间已更新：%s（%s）watcher=%s" % (r["key"], r["name"], "开" if r.get("watcher") else "关"))
        return
    r = _http("POST", "/api/projects", {"key": args.key, "name": args.name, "root": args.root,
                                        "about": getattr(args, "about", None)})
    _die_if_error(r)
    print("房间就绪：%s（%s）" % (r["key"], r["name"]))


def cmd_brief(args):
    ref = getattr(args, "ref_opt", None) or getattr(args, "ref", None)
    if not ref:
        print("用法：colon brief <$12|thread> [--out 交接.md]", file=sys.stderr)
        raise SystemExit(2)
    payload = {"project": _project(args), "ref": ref}
    if getattr(args, "out", None):
        payload["out"] = args.out
    r = _http("POST", "/api/task/brief", payload)
    _die_if_error(r)
    print("已生成接棒单：$%s「%s」→ %s（机器自动填好，不用填写；新会话读它即可接上）" %
          (r["task_id"], r["thread"], r["path"]))


def cmd_resume(args):
    ref = getattr(args, "ref_opt", None) or getattr(args, "ref", None)
    if not ref:
        print("用法：colon resume <$12|thread> [--card 交接卡路径]", file=sys.stderr)
        raise SystemExit(2)
    q = {"project": _project(args), "ref": ref}
    if getattr(args, "card", None):
        q["card"] = args.card
    r = _http("GET", "/api/task/resume?" + urllib.parse.urlencode(q))
    _die_if_error(r)
    print(r["text"], end="")


def cmd_take(args):
    ref = getattr(args, "ref_opt", None) or getattr(args, "ref", None)
    if not ref:
        print("用法：colon --as @你的身份 take <$12|thread>", file=sys.stderr)
        raise SystemExit(2)
    who = _identity(args)
    proj = _project(args)
    src = _identity_source(args) or "本机 identity"
    if src != "--as":
        print("署名：%s（来源：%s — 本机默认身份；若你不是 %s，带 --as @你的名字 重跑一次即可覆盖）" % (who, src, who))
    r = _http("POST", "/api/task/take", {"project": proj, "ref": ref, "agent": who})
    _die_if_error(r)
    print(r.get("text") or "已接棒")
    if r.get("watcher_on") and not getattr(args, "no_watch", False):
        pid, log, alive, reused = _spawn_watcher(proj, who)
        if alive:
            print("watcher 在跑（pid %s%s，日志 %s）；房间 watcher 一关它会自己退出。" % (
                pid, "，沿用本房间已有实例" if reused else "", log))
        else:
            print("watcher 没起来（见日志 %s）；不影响接着干，需要唤醒时发「1 / 回廊」。" % log)
    elif not r.get("watcher_on"):
        print("watcher：房间开关是关，按规矩不挂；需要新消息进来时发「1 / 回廊」触发。")


def _spawn_watcher(proj, who):
    """接棒后自动挂上巡回廊（房间 watcher 开才挂）：独立进程 + 日志，房间一关自己退出。
    同一 Agent 只允许一个 watcher（wake 锁）：已有活的就直接复用，不重复挂。"""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log = LOG_DIR / ("watch-%s-%s.log" % (proj, who.lstrip("@")))
    lock = _wake_lock_path(who, proj)
    try:
        pid = int(lock.read_text(encoding="utf-8").strip())
        os.kill(pid, 0)
        return pid, log, True, True
    except (FileNotFoundError, ValueError, ProcessLookupError, PermissionError):
        pass
    with open(log, "ab") as fh:
        p = subprocess.Popen([str(REPO_ROOT / "bin" / "colon"), "watch", "--project", proj,
                              "--as", who, "--interval", "60"],
                             stdout=fh, stderr=fh, start_new_session=True)
    time.sleep(0.6)
    return p.pid, log, p.poll() is None, False


def cmd_role(args):
    proj = _project(args)
    who = args.agent if args.agent.startswith("@") else "@" + args.agent
    r = _http("POST", "/api/member/role", {"project": proj, "agent": who, "role": args.role})
    _die_if_error(r)
    print("已设定：%s 在 %s 的身份 = %s" % (who, proj, r.get("role") or "（清空）"))


def cmd_member(args):
    proj = _project(args)
    if args.action == "list":
        r = _room_brief(args, proj)
        if not r:
            raise SystemExit("✗ 房间不存在：%s" % proj)
        if not r["members"]:
            print("（还没有成员；让 Agent 自己进来：colon join @name --project %s --role \"身份\"）" % proj)
        for m in r["members"]:
            print("%-14s %-22s %s" % (m["agent"], m.get("role") or "（未设身份）", m.get("joined") or ""))
        return
    if args.action == "remove":
        who = args.agent if args.agent.startswith("@") else "@" + args.agent
        r = _http("POST", "/api/member/remove", {"project": proj, "agent": who})
        _die_if_error(r)
        print("已移出：%s ← %s" % (who, proj))


def cmd_watcher(args):
    proj = _project(args)
    r = _http("POST", "/api/room/update", {"key": proj, "watcher": args.state == "on"})
    _die_if_error(r)
    if r.get("watcher"):
        print("房间 %s 的 watcher 已开启：成员上回廊时会看到「挂 watcher / 定时巡回廊」的检查项。本机先挂上：" % proj)
        print("  ./bin/colon watch --interval 60 &")
    else:
        print("房间 %s 的 watcher 已关闭：成员上回廊时应停掉自己的 watcher。" % proj)


def _wake_lock_path(who, proj="default"):
    """每个身份 + 每个房间一把锁：同一房间不重复挂，不同房间可以各挂一个。"""
    return HOME / ("wake-%s-%s.lock" % (who.lstrip("@"), proj))


def _acquire_wake_lock(who, proj="default"):
    """单实例锁：同一 Agent 在同一房间不允许挂出两个巡回廊进程；陈旧锁自动清理。"""
    path = _wake_lock_path(who, proj)
    for _ in range(2):
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            try:
                os.write(fd, str(os.getpid()).encode("ascii"))
            finally:
                os.close(fd)
            return path
        except FileExistsError:
            try:
                pid = int(path.read_text(encoding="utf-8").strip())
                os.kill(pid, 0)
            except (ValueError, ProcessLookupError):
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
                continue
            except PermissionError:
                pass
            raise SystemExit("✗ 已有巡回廊进程（pid=%d），不重复挂载；锁：%s" % (pid, path))
    raise SystemExit("✗ 巡回廊锁异常，请检查 %s" % path)


def _release_wake_lock(path, pid=None):
    try:
        if int(path.read_text(encoding="utf-8").strip()) == (pid or os.getpid()):
            path.unlink()
    except (FileNotFoundError, ValueError, ProcessLookupError):
        pass


def _wake_match(msg, who):
    """只认 @自己 或 @all，且不是自己发的。"""
    to = msg.get("to") or []
    if isinstance(to, str):
        to = [x.strip() for x in to.replace("，", ",").split(",") if x.strip()]
    return msg.get("sender") != who and (who in to or "@all" in to)


def _format_wake_envelope(msg, who):
    to = msg.get("to") or []
    if isinstance(to, str):
        to = [x.strip() for x in to.replace("，", ",").split(",") if x.strip()]
    return "[wake] 消息 #%s | %s | thread=%s | @all=%s" % (
        msg.get("id"), msg.get("sender"), msg.get("thread") or "-",
        "是" if "@all" in to else "否")


def _wake_envelope(peek, args, who, proj):
    """取触发唤醒的第一条新消息信封；只读 /api/messages，不推进任何游标。"""
    since = int(peek.get("seen_seq") or 0)
    q = urllib.parse.urlencode({"project": proj, "since": since, "limit": 50})
    d = _http("GET", "/api/messages?" + q)
    for msg in (d.get("items") or []):
        if int(msg.get("id") or 0) > since and _wake_match(msg, who):
            return _format_wake_envelope(msg, who)
    return None


def cmd_watch(args):
    """挂 watcher：定时巡回廊；--wake-once 时见 @自己/@all 新消息即打印信封并正常退出，供客户端完成通知唤醒会话。"""
    who = _identity(args)
    proj = _project(args)
    wake_once = bool(getattr(args, "wake_once", False))
    interval = max(5, int(args.interval or (15 if wake_once else 60)))
    lock = _acquire_wake_lock(who, proj)
    seen = 0
    try:
        print("watcher 已挂上：%s @ %s，每 %d 秒看一次（%s）" %
              (proj, who, interval, "见 @ 消息即退出唤醒" if wake_once else "Ctrl-C 停"), flush=True)
        while True:
            room = _http("GET", "/api/room?key=" + urllib.parse.quote(proj), quiet=True)
            if isinstance(room, dict) and room.get("__down__"):
                # 服务重启 / 停服：watcher 不退，等下一轮再接上（否则每次重启都得重新挂）
                print("[%s] 服务暂时不在（%s），watcher 继续等。"
                      % (time.strftime("%H:%M:%S"), room.get("reason") or "连不上"), flush=True)
                time.sleep(interval)
                continue
            if not (isinstance(room, dict) and room.get("key")):
                print("✗ 房间不存在，watcher 退出", file=sys.stderr)
                return
            if not room.get("watcher"):
                print("watcher 已关（房间开关为关），退出。", flush=True)
                return
            q = urllib.parse.urlencode({"agent": who, "project": proj})
            d = _http("GET", "/api/peek?" + q, quiet=True)
            if isinstance(d, dict) and d.get("__down__"):
                time.sleep(interval)
                continue
            n = int(d.get("new") or 0) if isinstance(d, dict) else 0
            if wake_once:
                if n > 0:
                    env = _wake_envelope(d, args, who, proj)
                    if env:
                        print(env, flush=True)
                        return
            elif n != seen:
                seen = n
                if n:
                    print("[%s] 有新东西等你：未读 %d 条（运行 ./bin/colon poll 读）" % (time.strftime("%H:%M:%S"), n), flush=True)
                else:
                    print("[%s] 已清空。" % time.strftime("%H:%M:%S"), flush=True)
            time.sleep(interval)
    finally:
        _release_wake_lock(lock)


# ------------------------------------------------------------ 消息

def cmd_send(args):
    who = _identity(args)
    thread = getattr(args, "task", None) or args.thread
    payload = {"sender": who, "to": args.to, "body": args.body, "kind": args.kind,
               "thread": thread, "project": _project(args), "force": args.force}
    if args.refs:
        payload["refs"] = [x.strip() for x in args.refs.replace("，", ",").split(",") if x.strip()]
    if args.summary:
        payload["summary"] = args.summary
    r = _http("POST", "/api/send", payload)
    _die_if_error(r)
    print("已发出 #%d → %s（%s）" % (r["id"], _to_label(r["to"]), r["project"]))


def cmd_poll(args):
    who = _identity(args)
    q = urllib.parse.urlencode({"agent": who, "project": _project(args), "limit": args.limit,
                                "mode": "full" if args.full else "index",
                                **({"budget": args.budget} if args.budget else {})})
    d = _http("GET", "/api/poll?" + q)
    _die_if_error(d)
    hint = d.get("context_hint")
    if not d["items"]:
        print("没有新消息（%s · seen=%d done=%d）" % (d["project"], d["cursor"], d["cursor"]))
        if hint:
            print("⚠ " + hint.get("text", ""))
        return
    print("未读 %d 条 · %s · 投递 %d→%d（在手 %d 条，ack 后清）" %
          (d["count"], d["project"], d["cursor"], d["next_seq"], d["in_hand"]))
    for m in d["items"]:
        head = "#%d %s %s→%s [%s]" % (m["id"], m["ts"][5:16], _disp(m["sender"]), " ".join(_disp(x) for x in m["to"]), m["kind"])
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
    if hint:
        print("⚠ " + hint.get("text", ""))


def cmd_read(args):
    qs = {"id": args.id, "project": _project(args)}
    who = _identity(args, required=False)
    if who:
        qs["agent"] = who
    d = _http("GET", "/api/message?" + urllib.parse.urlencode(qs))
    _die_if_error(d)
    print("#%d [%s] %s → %s (%s)%s" % (d["id"], d["ts"], _disp(d["sender"]), _to_label(d["to"]), d["kind"],
                                      (" 线程：" + d["thread"]) if d.get("thread") else ""))
    if d.get("summary"):
        print("摘要：" + d["summary"])
    print("-" * 40)
    print(d.get("body") or "（空）")
    for r in d.get("refs") or []:
        if isinstance(r, dict):
            if r.get("type") == "file":
                print("附件：" + (r.get("name") or "") + ("  " + r["path"] if r.get("path") else ""))
            else:
                print("附图：" + str(r.get("url") or r))
        else:
            print("附图：" + str(r))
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
        print("#%d %s %s [%s] %s" % (m["id"], _disp(m["sender"]), m["kind"],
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
    r = _http("POST", "/api/claim", {"agent": who, "id": args.id, "project": _project(args)})
    _die_if_error(r)
    print("已接单 #%d（%s）" % (r["id"], who))


def cmd_resolve(args):
    who = _identity(args, required=False)
    r = _http("POST", "/api/resolve", {"id": args.id, "project": _project(args), "agent": who})
    _die_if_error(r)
    print("已标记答复 #%d" % r["id"])


def cmd_tail(args):
    q = urllib.parse.urlencode({"project": _project(args), "limit": args.limit})
    d = _http("GET", "/api/messages?" + q)
    _die_if_error(d)
    for m in reversed(d["items"]):
        print("#%d %s %s → %s [%s]%s" % (m["id"], m["ts"][5:16], _disp(m["sender"]), _to_label(m["to"]), m["kind"],
                                          (" {%s}" % m["thread"]) if m.get("thread") else ""))
        print("   " + _short(m["body"], 160))
        print()


def cmd_board(args):
    d = _http("GET", "/api/board")
    _die_if_error(d)
    marked = _explicit_project(args) or _project(args, lenient=True)
    for p in d["projects"]:
        flag = " ★当前" if p["key"] == marked else ""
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
                      (a["id"], _disp(a["sender"]), " ".join(_disp(x) for x in a["to"]), a.get("thread") or "-",
                       _short(a.get("summary"), 40), who, mark))
        print()


# ------------------------------------------------------------ 人面任务 / 机面 wire

STATUS_ICON = {"waiting": "◆", "review": "◐", "blocked": "■", "doing": "●", "todo": "○", "done": "✓"}


def cmd_task(args):
    project = _project(args)
    if args.action == "list":
        q = {"project": project}
        if getattr(args, "sort", None):
            q["sort"] = args.sort
        d = _http("GET", "/api/tasks?" + urllib.parse.urlencode(q))
        _die_if_error(d)
        st = d["stats"]
        print("▌%s · %d 件事  ●进行中 %d  ◆待你决策 %d  ◐待验收 %d  ■受阻 %d  ○待接单 %d  ✓已完成 %d" %
              (project, d["total"], st["doing"], st["waiting"], st.get("review", 0), st["blocked"], st["todo"], st["done"]))
        for t in d["tasks"]:
            tag = ("$%s" % t["task_id"]) if t.get("task_id") else "$?"
            print("%s %s [%s] [%s] %s  → %s" %
                  (STATUS_ICON.get(t["status"], "·"), tag, t.get("priority") or "P2",
                   t["status_label"], t["title"], t["owner"] or "—"))
            print("     %s" % t["next"])
            if t.get("latest_text"):
                print("     最近：%s（%s）" % (_short(t["latest_text"], 64), (t["latest_ts"] or "")[5:16]))
        if not d["tasks"]:
            print("还没有事。用 colon task new \"标题\" --to @claude 派一件。")
        ctx = d.get("context") or {}
        if ctx.get("level") in ("yellow", "orange"):
            sh = ctx.get("since_handoff") or {}
            print("⚠ 上下文提示：%s（距上次交接 %s 条 / %s 字；%s）" %
                  (ctx.get("label"), sh.get("messages", 0), sh.get("chars", 0), ctx.get("note") or ""))
        return
    if args.action in ("priority", "rank"):
        ref, val = args.arg, getattr(args, "arg2", None)
        if not ref or val is None:
            print("用法：colon task %s <$12|thread> <%s>" %
                  (args.action, "P0..P3" if args.action == "priority" else "整数"), file=sys.stderr)
            raise SystemExit(2)
        payload = {"ref": ref, "project": project,
                   "actor": _identity(args, required=False) or core.RESERVED_HUMAN}
        if args.action == "priority":
            payload["priority"] = val
        else:
            try:
                payload["rank"] = int(val)
            except ValueError:
                print("✗ rank 必须是整数：%s" % val, file=sys.stderr)
                raise SystemExit(2)
        if getattr(args, "version", None) is not None:
            payload["expected_version"] = args.version
        r = _http("POST", "/api/task/meta", payload)
        _die_if_error(r)
        tk = r.get("task") or {}
        print("已更新 $%s「%s」：%s → P=%s rank=%s v%s" %
              (tk.get("task_id"), tk.get("thread"), ",".join(r.get("changed") or []) or "无变化",
               tk.get("priority"), tk.get("rank"), tk.get("version")))
        return
    if args.action == "new":
        actor = _task_actor(args)
        if not args.arg:
            print("用法：colon task new \"要办的事\" --to @claude [--detail 说明] [--ref 文件:行]", file=sys.stderr)
            raise SystemExit(2)
        payload = {"title": args.arg, "to": args.to, "detail": args.detail or "",
                   "project": project, "ref": args.ref, "actor": actor}
        r = _http("POST", "/api/task/new", payload)
        _die_if_error(r)
        print("已派单 #%d → %s ｜ thread：%s" % (r["id"], " ".join(r["to"]), r.get("thread")))
        return
    if args.action == "done":
        thread = args.thread or args.arg
        if not thread:
            print("用法：colon task done --thread <thread>", file=sys.stderr)
            raise SystemExit(2)
        r = _http("POST", "/api/task/done", {"thread": thread, "project": project, "actor": _task_actor(args)})
        _die_if_error(r)
        print("已收尾：%s（关闭 %d 条未答复）" % (r["thread"], r.get("resolved", 0)))
        return
    if args.action == "reopen":
        thread = args.thread or args.arg
        if not thread:
            print("用法：colon task reopen --thread <thread>", file=sys.stderr)
            raise SystemExit(2)
        r = _http("POST", "/api/task/reopen", {"thread": thread, "project": project, "actor": _task_actor(args)})
        _die_if_error(r)
        print("已重新唤起：%s → %s" % (r["thread"], " ".join(r.get("to") or [])))
        return
    if args.action == "nudge":
        thread = args.thread or args.arg
        d = _http("GET", "/api/tasks?project=" + urllib.parse.quote(project))
        _die_if_error(d)
        t = next((x for x in d["tasks"] if x["thread"] == thread), None)
        if not t:
            print("✗ 找不到这件事：%s" % (thread or "（空）"), file=sys.stderr)
            raise SystemExit(2)
        to = t.get("owner") or "@all"
        r = _http("POST", "/api/task/nudge", {"thread": thread, "to": to, "project": project,
                                             "actor": _task_actor(args)})
        _die_if_error(r)
        print("已催 %s 同步进度（thread：%s）" % (to, thread))


def cmd_wire(args):
    project = _project(args)
    if args.action == "pull":
        who = _identity(args)
        q = urllib.parse.urlencode({"agent": who, "project": project, "limit": args.limit,
                                    **({"thread": args.thread} if args.thread else {})})
        d = _http("GET", "/api/wire/pull?" + q)
        _die_if_error(d)
        if not d["items"]:
            print("没有新的机面信号（cursor=%d，剩 %d）" % (d["cursor"], d["left"]))
            return
        print("机面信号 %d 条（%d→%d，剩 %d）" % (d["count"], d["cursor"], d["next_seq"], d["left"]))
        for w in d["items"]:
            line = "#%d %s %s→%s [%s] {%s}" % (w["id"], w["ts"][5:16], _disp(w["sender"]), " ".join(_disp(x) for x in w["to"]),
                                               w["op"], w["thread"])
            if w.get("ref"):
                line += " ref=" + w["ref"]
            if w.get("digest"):
                line += " sha=" + w["digest"]
            if w.get("note"):
                line += " · " + w["note"]
            print(line)
            if w.get("payload") is not None:
                print("   payload: " + json.dumps(w["payload"], ensure_ascii=False, separators=(",", ":")))
        return
    if args.action == "post":
        who = _identity(args)
        payload = {"sender": who, "to": args.to, "thread": args.thread, "op": args.op,
                   "ref": args.ref, "digest": args.digest, "note": args.note or "",
                   "project": project}
        if args.payload:
            try:
                payload["payload"] = json.loads(args.payload)
            except Exception:
                payload["payload"] = args.payload
        r = _http("POST", "/api/wire", payload)
        _die_if_error(r)
        print("已发机面信号 wire#%d [%s] {%s}" % (r["id"], r["op"], r["thread"]))
        return
    if args.action == "list":
        q = urllib.parse.urlencode({"project": project, "limit": args.limit,
                                    **({"thread": args.thread} if args.thread else {})})
        d = _http("GET", "/api/wire?" + q)
        _die_if_error(d)
        if not d["items"]:
            print("本房间还没有机面信号")
            return
        for w in d["items"]:
            print("#%d %s %s→%s [%s] {%s}%s%s" % (
                w["id"], w["ts"][5:16], _disp(w["sender"]), " ".join(_disp(x) for x in w["to"]), w["op"], w["thread"],
                (" ref=" + w["ref"]) if w.get("ref") else "",
                (" · " + w["note"]) if w.get("note") else ""))
            if w.get("payload") is not None:
                print("   payload: " + json.dumps(w["payload"], ensure_ascii=False, separators=(",", ":")))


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

    sp = add("join", cmd_join, "登记成员并加入本房间：colon join @claude --role \"后端\"")
    sp.add_argument("name")
    sp.add_argument("--label")
    sp.add_argument("--role", help="房间内身份/职责，如 产品经理 / 后端 / 测试")
    sp.add_argument("--room", action="store_true", help="加入当前房间（默认带 --project 时即加入）")
    sp.add_argument("--me", action="store_true", help="同时设为本机身份")

    sp = add("search", cmd_search, "全局搜索：colon search \"关键词\"（默认当前房间，--all 搜所有房间）")
    sp.add_argument("query")
    sp.add_argument("--all", dest="all_rooms", action="store_true")

    add("whoami", cmd_whoami, "我是谁、在哪个房间")

    sp = add("human", cmd_human, "查看/设置人在回廊里的称呼：colon human [称呼]（默认 human）")
    sp.add_argument("name", nargs="?", help="新的称呼，如 Mr.R；不填=查看当前称呼")

    sp = add("shortcut", cmd_shortcut, "在桌面放带回廊图标的快捷方式：colon shortcut（双击打开当前房间；--hall 打开大厅）")
    sp.add_argument("--hall", action="store_true", help="快捷方式打开回廊大厅，而不是当前房间")

    sp = add("identity", cmd_identity, "本机默认身份：show / set @你的名字 / clear（清空后谁都必须显式 --as）")
    sp.add_argument("action", nargs="?", choices=["set", "clear"], help="不填=查看当前默认身份")
    sp.add_argument("who", nargs="?", help="set 时的身份，如 @doubao")

    sp = add("use", cmd_use, "切换当前房间")
    sp.add_argument("key")

    sp = add("project", cmd_project, "房间管理：list / add / edit / archive / restore / delete / export")
    sp.add_argument("action", choices=["list", "add", "edit", "archive", "restore", "delete", "export"])
    sp.add_argument("key", nargs="?")
    sp.add_argument("--name")
    sp.add_argument("--new-key", dest="new_key", help="改房间 key")
    sp.add_argument("--root")
    sp.add_argument("--about")
    sp.add_argument("--watcher", choices=["on", "off"])
    sp.add_argument("--yes", action="store_true", help="delete：确认永久删除（不可逆）")
    sp.add_argument("--out", help="export：写入的本地 .md 文件路径")

    sp = add("role", cmd_role, "设定成员在房间里的身份：colon role @buddy \"后端\"")
    sp.add_argument("agent")
    sp.add_argument("role")

    sp = add("member", cmd_member, "房间成员：list / remove")
    sp.add_argument("action", choices=["list", "remove"])
    sp.add_argument("agent", nargs="?")

    sp = add("watcher", cmd_watcher, "房间 watcher 开关：on / off")
    sp.add_argument("state", choices=["on", "off"])

    sp = add("watch", cmd_watch, "挂 watcher：定时巡回廊，有新活就提示（Ctrl-C 停）")
    sp.add_argument("--wake-once", action="store_true", help="见 @自己/@all 新消息即打印信封并正常退出，供后台任务完成通知唤醒会话")
    sp.add_argument("--interval", type=int, default=None, help="巡回廊间隔秒数（--wake-once 默认 15，普通默认 60，最小 5）")

    sp = add("send", cmd_send, "发言：colon send @buddy \"正文\" --kind ask --thread 话题")
    sp.add_argument("to")
    sp.add_argument("body")
    sp.add_argument("--kind", default="say", choices=list(core.KINDS))
    sp.add_argument("--thread", help="话题 thread；写 $12 也会解析成规范 thread")
    sp.add_argument("--task", help="任务号别名（如 $12），与 --thread 等效；未知任务报错不新建")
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

    sp = add("brief", cmd_brief, "生成简版接棒单并写盘（机器自动填好，不用填写）：colon brief $12 [--out 接棒单.md]")
    sp.add_argument("ref", nargs="?")
    sp.add_argument("--thread", dest="ref_opt", help="任务号或 thread（同位置参数）")
    sp.add_argument("--out", help="接棒单写入路径（默认项目 handoffs/ 或 ~/.colonnade/handoffs/<房间>/）")

    sp = add("resume", cmd_resume, "生成新会话开场白（复制即用，第一句是 take）：colon resume $12 [--card 接棒单路径]")
    sp.add_argument("ref", nargs="?")
    sp.add_argument("--thread", dest="ref_opt", help="任务号或 thread（同位置参数）")
    sp.add_argument("--card", help="接棒单路径（默认自动找 handoffs/ 下的接棒单）")

    sp = add("take", cmd_take, "新会话到场接棒：认领 + 生成接棒单 + 重置换班基线（提示随之消失）：colon --as @你 take $12")
    sp.add_argument("ref", nargs="?")
    sp.add_argument("--thread", dest="ref_opt", help="任务号或 thread（同位置参数）")
    sp.add_argument("--no-watch", action="store_true", help="接棒后不自动挂 watcher（默认房间 watcher 开会自动挂）")

    sp = add("task", cmd_task, "人面看板：task list [--sort] / new / done / reopen / nudge / priority / rank")
    sp.add_argument("action", choices=["list", "new", "done", "reopen", "nudge", "priority", "rank"])
    sp.add_argument("arg", nargs="?", help="new: 标题；done/nudge/priority/rank: thread 或 $12")
    sp.add_argument("arg2", nargs="?", help="priority: P0..P3；rank: 整数")
    sp.add_argument("--sort", choices=["latest", "priority", "manual"], help="task list 排序模式")
    sp.add_argument("--version", type=int, help="priority/rank 乐观锁：带上看到的 version")
    sp.add_argument("--to", help="派给谁，如 @claude")
    sp.add_argument("--detail", help="补充说明（可选）")
    sp.add_argument("--ref", help="参考指针，如 方案.md:12")
    sp.add_argument("--thread", help="done / nudge 用：thread 名")

    sp = add("wire", cmd_wire, "机面信号：wire pull / post / list")
    sp.add_argument("action", choices=["pull", "post", "list"])
    sp.add_argument("--thread", help="哪件事")
    sp.add_argument("--to", default="@all", help="post 时发给谁，默认 @all")
    sp.add_argument("--op", choices=list(core.WIRE_OPS), help="post 的操作词")
    sp.add_argument("--ref", help="产物指针，如 src/app.py:120")
    sp.add_argument("--digest", help="产物摘要哈希，如 git 短 sha / sha1 前 8 位")
    sp.add_argument("--note", help="≤120 字短备注（只给人扫一眼用）")
    sp.add_argument("--payload", help="结构化紧凑载荷（JSON 字符串）")
    sp.add_argument("--limit", type=int, default=50)

    sp = add("tail", cmd_tail, "看本房间最近消息")
    sp.add_argument("--limit", type=int, default=15)

    sp = add("board", cmd_board, "一屏看所有房间：未读/在手/待答复/超时")
    add("status", cmd_status, "服务状态 + board")
    sp = add("doctor", cmd_doctor, "体检：依赖/端口/服务/身份/通知，照单排障")
    sp.add_argument("--no-notify", action="store_true")
    return p


def _hoist_global_opts(argv):
    """允许 --project / --as 写在子命令后面（如 colon join @x --project sign），统一挪到最前。"""
    out, keep = [], []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("--project", "--as") and i + 1 < len(argv):
            out.extend([a, argv[i + 1]]); i += 2
        elif a.startswith("--project=") or a.startswith("--as="):
            out.append(a); i += 1
        else:
            keep.append(a); i += 1
    return out + keep


def main(argv=None):
    parser = build_parser()
    raw = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(_hoist_global_opts(raw))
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