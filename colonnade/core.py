#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Colonnade core · 数据层与规则引擎（HTTP / CLI / MCP 共用同一份逻辑）

核心约定：
1. SQLite 是唯一真相；messages.id 即全局单调序号。
2. 一切按 project 隔离：消息、未读、游标都属于某个房间。
3. 双游标：seen（读到了哪）与 done（处理完了哪）。红点看 seen，待办看 done。
4. 规矩写进代码：长度上限、指针校验、线程必填、ack 必须带凭据（--proof）。
"""

import json
import os
import re
import sqlite3
from datetime import datetime
from pathlib import Path

HOME = Path(os.environ.get("COLON_HOME", Path.home() / ".colonnade"))
DB_PATH = Path(os.environ.get("COLON_DB", str(HOME / "colonnade.db")))

KINDS = ("say", "ask", "handoff", "blocker")
STRICT_KINDS = ("ask", "handoff", "blocker")
AGENT_RE = re.compile(r"^@[A-Za-z0-9][A-Za-z0-9_\-\u4e00-\u9fa5]{0,23}$")
# 指针：file.md:120 / §5.6 / #88 / https://...
POINTER_RE = re.compile(
    r"([\w\-./\u4e00-\u9fa5]+\.(?:md|py|js|ts|tsx|jsx|html|json|sql|txt|ya?ml|sh|go|rs|java):\d+"
    r"|§\s*\d[\d.]*|#\d+|https?://\S+)"
)
RESERVED_HUMAN = "@human"

HOME.mkdir(parents=True, exist_ok=True)


class RuleError(ValueError):
    """一条被墙上规矩拦下的消息。code 供程序判断，hint 直接给人看。"""

    def __init__(self, code, message, hint=""):
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint

    def as_dict(self):
        return {"error": self.message, "code": self.code, "hint": self.hint}


def _env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except Exception:
        return default


MAX_BODY = _env_int("COLON_MAX_BODY", 600)
ACK_GRACE_MIN = _env_int("COLON_ACK_GRACE_MIN", 15)


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
  id      INTEGER PRIMARY KEY AUTOINCREMENT,
  key     TEXT UNIQUE NOT NULL,
  name    TEXT NOT NULL,
  root    TEXT,
  created TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS agents (
  name      TEXT PRIMARY KEY,
  kind      TEXT NOT NULL DEFAULT 'agent',
  label     TEXT,
  created   TEXT NOT NULL,
  last_seen TEXT
);
CREATE TABLE IF NOT EXISTS messages (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  ts           TEXT NOT NULL,
  project_id   INTEGER NOT NULL,
  sender       TEXT NOT NULL,
  to_json      TEXT NOT NULL,
  kind         TEXT NOT NULL DEFAULT 'say',
  thread       TEXT,
  body         TEXT NOT NULL,
  summary      TEXT,
  refs         TEXT,
  needs_reply  INTEGER NOT NULL DEFAULT 0,
  state        TEXT NOT NULL DEFAULT 'open',
  claimed_by   TEXT,
  claimed_at   TEXT,
  meta         TEXT
);
CREATE TABLE IF NOT EXISTS cursors (
  agent        TEXT NOT NULL,
  project_id   INTEGER NOT NULL,
  seen_seq     INTEGER NOT NULL DEFAULT 0,
  done_seq     INTEGER NOT NULL DEFAULT 0,
  last_offered INTEGER NOT NULL DEFAULT 0,
  updated      TEXT,
  PRIMARY KEY (agent, project_id)
);
CREATE INDEX IF NOT EXISTS idx_msg_proj ON messages(project_id, id);
CREATE INDEX IF NOT EXISTS idx_msg_ts ON messages(ts);
"""


def init_db():
    conn = connect()
    conn.executescript(SCHEMA)
    now = now_str()
    if not conn.execute("SELECT 1 FROM projects WHERE key='default'").fetchone():
        conn.execute("INSERT INTO projects(key, name, root, created) VALUES(?,?,?,?)",
                     ("default", "大厅", None, now))
    conn.execute("INSERT OR IGNORE INTO agents(name, kind, label, created, last_seen) VALUES(?,?,?,?,?)",
                 (RESERVED_HUMAN, "human", "我", now, now))
    conn.commit()
    conn.close()


# ---------------------------------------------------------------- 项目

def slugify(text):
    s = re.sub(r"[^A-Za-z0-9\u4e00-\u9fa5]+", "-", (text or "").strip().lower()).strip("-")
    if not s:
        raise RuleError("bad_project", "项目 key 不能为空")
    if not re.match(r"^[a-z0-9\u4e00-\u9fa5][a-z0-9\u4e00-\u9fa5\-]{0,31}$", s):
        raise RuleError("bad_project", "项目 key 只能用字母/数字/中文/连字符，最长 32 位", "例：qdh、stellar、xm-sleep")
    return s


def add_project(key, name=None, root=None):
    key = slugify(key)
    conn = connect()
    row = conn.execute("SELECT * FROM projects WHERE key=?", (key,)).fetchone()
    if row:
        if name or root:
            conn.execute("UPDATE projects SET name=COALESCE(?,name), root=COALESCE(?,root) WHERE key=?",
                         (name, root, key))
            conn.commit()
        conn.close()
        return get_project(key)
    conn.execute("INSERT INTO projects(key, name, root, created) VALUES(?,?,?,?)",
                 (key, name or key, root, now_str()))
    conn.commit()
    conn.close()
    return get_project(key)


def get_project(key):
    conn = connect()
    row = conn.execute("SELECT * FROM projects WHERE key=?", (key,)).fetchone()
    conn.close()
    if not row:
        raise RuleError("no_project", "项目不存在：%s" % key, "先 colon project add %s，或 colon project list 看看" % key)
    return dict(row)


def list_projects():
    conn = connect()
    rows = [dict(r) for r in conn.execute("SELECT * FROM projects ORDER BY id").fetchall()]
    conn.close()
    return rows


def _pid(conn, project):
    if isinstance(project, int):
        return project
    if project is None:
        project = "default"
    row = conn.execute("SELECT id FROM projects WHERE key=?", (project,)).fetchone()
    if not row:
        raise RuleError("no_project", "项目不存在：%s" % project,
                        "colon project add %s --name \"项目名\"" % project)
    return row["id"]


# ---------------------------------------------------------------- 成员

def join(name, kind="agent", label=None):
    if not AGENT_RE.match(name or ""):
        raise RuleError("bad_name", "名字不合法：%r" % name, "形如 @claude / @trae / @qwen，@ 开头，2-24 位字母数字中文连字符")
    if name == RESERVED_HUMAN and kind != "human":
        raise RuleError("reserved", "@human 是保留给网页端真人的身份，agent 请换个名字")
    conn = connect()
    conn.execute(
        "INSERT INTO agents(name, kind, label, created, last_seen) VALUES(?,?,?,?,?) "
        "ON CONFLICT(name) DO UPDATE SET label=COALESCE(excluded.label, agents.label), last_seen=excluded.last_seen",
        (name, kind, label or name.lstrip("@"), now_str(), now_str()),
    )
    conn.commit()
    conn.close()
    return {"ok": True, "name": name, "kind": kind, "label": label or name.lstrip("@")}


def list_agents():
    conn = connect()
    rows = [dict(r) for r in conn.execute("SELECT * FROM agents ORDER BY kind DESC, name").fetchall()]
    conn.close()
    return rows


def check_agent(conn, name, field="agent"):
    if not name or not AGENT_RE.match(name):
        raise RuleError("bad_identity", "%s 不合法：%r" % (field, name),
                        "身份用 --as @name，或 export COLON_AGENT=@name，或 colon join @name")
    row = conn.execute("SELECT name FROM agents WHERE name=?", (name,)).fetchone()
    if not row:
        raise RuleError("unregistered", "身份还没登记：%s" % name,
                        "先执行：colon join %s" % name)
    return name


def _check_to(conn, to):
    if isinstance(to, str):
        to = [t.strip() for t in re.split(r"[,，\s]+", to) if t.strip()]
    to = [t.strip() for t in (to or [])] or ["@all"]
    out = []
    for t in to:
        if t == "@all":
            out.append(t)
            continue
        if not AGENT_RE.match(t):
            raise RuleError("bad_to", "收件人不合法：%s" % t)
        if not conn.execute("SELECT 1 FROM agents WHERE name=?", (t,)).fetchone():
            raise RuleError("unknown_to", "收件人不在回廊里：%s" % t,
                            "让对方先 colon join %s，或写成 @all" % t)
        out.append(t)
    return out


# ---------------------------------------------------------------- 规则

def _make_summary(body, explicit=None):
    if explicit:
        return explicit.strip()[:120]
    line = ""
    for raw in (body or "").splitlines():
        if raw.strip():
            line = raw.strip()
            break
    line = re.sub(r"^[#>*`_\-\s]+", "", line).strip()
    line = line.replace("**", "").replace("`", "")
    return line if len(line) <= 80 else line[:78] + "…"


def find_pointer(text):
    m = POINTER_RE.search(text or "")
    return m.group(1) if m else None


def validate_message(kind, thread, body, refs=None, force=False):
    """墙上规矩：短、有指针、单话题、有线程。违反就拦，--force 才放行。"""
    body = (body or "").strip()
    if not body and not refs:
        raise RuleError("empty", "空消息：正文和图片至少要有一样")
    chars = len(body)
    over_len = chars > MAX_BODY
    missing_thread = kind in STRICT_KINDS and not (thread or "").strip()
    missing_ptr = kind in STRICT_KINDS and not (find_pointer(body) or refs)
    if force:
        return
    if over_len:
        raise RuleError(
            "too_long",
            "正文 %d 字，超过上限 %d 字" % (chars, MAX_BODY),
            "回廊只送信封不送货物：正文压到 %d 字内写结论 + 指针（如 方案.md:120），全文放文档。确需长文加 --force" % MAX_BODY,
        )
    if missing_thread:
        raise RuleError("no_thread", "%s 必须带 --thread（一条消息只谈一件事）" % kind,
                        "例：--thread 主体认证；同一话题沿用同一个 thread")
    if missing_ptr:
        raise RuleError("no_pointer", "%s 必须带指针（文件:行 / §小节 / #消息 / 链接）" % kind,
                        "例：07-方案.md:120 —— 结论是……请同步 §5.4")


# ---------------------------------------------------------------- 发消息

def send(sender, to, body="", kind="say", thread=None, project="default", refs=None,
         needs_reply=None, summary=None, force=False, meta=None):
    body = (body or "").strip()
    if kind not in KINDS:
        kind = "say"
    thread = (thread or "").strip() or None
    validate_message(kind, thread, body, refs, force)
    conn = connect()
    try:
        check_agent(conn, sender, "sender")
        to = _check_to(conn, to)
        pid = _pid(conn, project)
        if needs_reply is None:
            needs_reply = 1 if kind == "ask" else 0
        m = dict(meta or {})
        if force:
            m["forced"] = True
        cur = conn.execute(
            """INSERT INTO messages(ts, project_id, sender, to_json, kind, thread, body, summary, refs,
                                    needs_reply, state, meta)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (now_str(), pid, sender, json.dumps(to, ensure_ascii=False), kind, thread, body,
             _make_summary(body, summary), json.dumps(refs, ensure_ascii=False) if refs else None,
             int(bool(needs_reply)), "open", json.dumps(m, ensure_ascii=False) if m else None),
        )
        new_id = cur.lastrowid
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "id": new_id, "ts": now_str(), "to": to, "project": project}


# ---------------------------------------------------------------- 收消息

def _addressed_sql(agent):
    return "(to_json LIKE '%\"@all\"%' OR to_json LIKE ?)", f'%"{agent}"%'


def _row_to_dict(r, full=True):
    d = dict(r)
    try:
        d["to"] = json.loads(d.pop("to_json", "[]"))
    except Exception:
        d["to"] = []
    try:
        d["refs"] = json.loads(d["refs"]) if d.get("refs") else []
    except Exception:
        d["refs"] = []
    try:
        d["meta"] = json.loads(d["meta"]) if d.get("meta") else {}
    except Exception:
        d["meta"] = {}
    if not full:
        body = d.pop("body", "") or ""
        d["chars"] = len(body)
        d["pointer"] = find_pointer(body)
        d.pop("refs", None)
        d["refs_count"] = len(json.loads(r["refs"])) if r["refs"] else 0
    return d


def _cursor(conn, agent, pid):
    row = conn.execute("SELECT * FROM cursors WHERE agent=? AND project_id=?", (agent, pid)).fetchone()
    if row:
        return dict(row)
    conn.execute("INSERT OR IGNORE INTO cursors(agent, project_id, seen_seq, done_seq, last_offered, updated) VALUES(?,?,0,0,0,?)",
                 (agent, pid, now_str()))
    return {"agent": agent, "project_id": pid, "seen_seq": 0, "done_seq": 0, "last_offered": 0}


def _count(conn, agent, pid, after_col):
    sql, pat = _addressed_sql(agent)
    return conn.execute(
        "SELECT COUNT(*) AS n FROM messages WHERE project_id=? AND id > ? AND sender != ? AND " + sql,
        (pid, after_col, agent, pat),
    ).fetchone()["n"]


def peek(agent, project="default"):
    """只看一眼：未读/在手/待办，不推进任何游标。"""
    conn = connect()
    try:
        pid = _pid(conn, project)
        c = _cursor(conn, agent, pid)
        new = _count(conn, agent, pid, c["seen_seq"])
        pending = _count(conn, agent, pid, c["done_seq"])
        return {"agent": agent, "project": project, "new": new, "pending": pending,
                "seen_seq": c["seen_seq"], "done_seq": c["done_seq"]}
    finally:
        conn.close()


def poll(agent, project="default", limit=20, mode="index", budget=None):
    """取未读（id > seen_seq）。index 模式只回索引行；full 模式在预算内回全文。"""
    conn = connect()
    try:
        check_agent(conn, agent)
        pid = _pid(conn, project)
        c = _cursor(conn, agent, pid)
        last = c["seen_seq"]
        sql, pat = _addressed_sql(agent)
        rows = conn.execute(
            "SELECT * FROM messages WHERE project_id=? AND id > ? AND sender != ? AND " + sql +
            " ORDER BY id ASC LIMIT ?",
            (pid, last, agent, pat, int(limit)),
        ).fetchall()
        items = []
        used = 0
        effective = mode
        for r in rows:
            if effective == "full":
                cost = len(r["body"] or "")
                if budget is not None and used + cost > budget and items:
                    effective = "index"
                elif budget is not None and used + cost > budget:
                    effective = "index"
            if effective == "full":
                items.append(_row_to_dict(r, full=True))
                used += len(r["body"] or "")
            else:
                items.append(_row_to_dict(r, full=False))
        next_seq = max([r["id"] for r in rows], default=last)
        if rows:
            conn.execute(
                "UPDATE cursors SET seen_seq=?, last_offered=MAX(COALESCE(last_offered,0), ?), updated=? "
                "WHERE agent=? AND project_id=?",
                (next_seq, next_seq, now_str(), agent, pid),
            )
            conn.execute("UPDATE agents SET last_seen=? WHERE name=?", (now_str(), agent))
            conn.commit()
        new_left = _count(conn, agent, pid, next_seq)
        done = c["done_seq"]
        in_hand = conn.execute(
            "SELECT COUNT(*) AS n FROM messages WHERE project_id=? AND id > ? AND id <= ? AND sender != ? AND " + sql,
            (pid, done, next_seq, agent, pat),
        ).fetchone()["n"]
    finally:
        conn.close()
    out = {"agent": agent, "project": project, "cursor": last, "next_seq": next_seq,
           "count": len(items), "mode": effective, "unread_left": new_left,
           "in_hand": in_hand, "items": items}
    if budget is not None:
        out["budget"] = budget
        out["chars_used"] = used
    return out


def read(msg_id):
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM messages WHERE id=?", (int(msg_id),)).fetchone()
        if not row:
            raise RuleError("not_found", "消息不存在：#%s" % msg_id)
        return _row_to_dict(row, full=True)
    finally:
        conn.close()


def pending(agent, project="default", limit=50):
    """在手：读到了但还没 ack 掉的消息（done < id <= seen）。"""
    conn = connect()
    try:
        pid = _pid(conn, project)
        c = _cursor(conn, agent, pid)
        sql, pat = _addressed_sql(agent)
        rows = conn.execute(
            "SELECT * FROM messages WHERE project_id=? AND id > ? AND id <= ? AND sender != ? AND " + sql +
            " ORDER BY id ASC LIMIT ?",
            (pid, c["done_seq"], c["seen_seq"], agent, pat, int(limit)),
        ).fetchall()
        return {"agent": agent, "project": project, "done_seq": c["done_seq"],
                "seen_seq": c["seen_seq"], "count": len(rows),
                "items": [_row_to_dict(r, full=False) for r in rows]}
    finally:
        conn.close()


def _check_proof(conn, upto, proof):
    """凭据校验：文件真实存在，且在本条消息之后被改过。"""
    if not proof:
        return None
    raw = proof.strip()
    path_part, line = raw, None
    m = re.match(r"^(.*):(\d+)$", raw)
    if m:
        path_part, line = m.group(1), int(m.group(2))
    p = Path(path_part).expanduser()
    if not p.is_absolute():
        raise RuleError("bad_proof", "凭据路径要写绝对路径：%s" % proof)
    if not p.is_file():
        raise RuleError("bad_proof", "凭据文件不存在：%s" % path_part,
                        "先真正落盘，再 ack；或 --force 跳过校验")
    row = conn.execute("SELECT ts FROM messages WHERE id=?", (int(upto),)).fetchone()
    msg_ts = row["ts"] if row else ""
    mtime = datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
    if msg_ts and mtime < msg_ts:
        raise RuleError("stale_proof",
                        "凭据文件最后修改时间（%s）早于这条消息（%s）" % (mtime, msg_ts),
                        "改完文件再 ack；或 --force")
    return {"path": str(p), "line": line, "mtime": mtime}


def ack(agent, upto=None, project="default", proof=None, force=False):
    """把 done 游标推到 upto（不得越过真正投递过的 last_offered）。"""
    conn = connect()
    try:
        check_agent(conn, agent)
        pid = _pid(conn, project)
        c = _cursor(conn, agent, pid)
        last, offered = c["done_seq"], c["last_offered"]
        want = last if upto is None else int(upto)
        if offered > last:
            new = max(last, min(want, offered))
        else:
            new = last
        clamped = new < want
        proof_info = None
        if new > last and proof and not force:
            proof_info = _check_proof(conn, new, proof)
        if new > last and not proof and not force and _env_int("COLON_ACK_REQUIRE_PROOF", 0) == 1:
            raise RuleError("no_proof", "本机开启了强制凭据：ack 需要 --proof 文件:行")
        conn.execute(
            "UPDATE cursors SET done_seq=?, seen_seq=MAX(seen_seq, ?), updated=? WHERE agent=? AND project_id=?",
            (new, new, now_str(), agent, pid),
        )
        conn.execute("UPDATE agents SET last_seen=? WHERE name=?", (now_str(), agent))
        conn.commit()
        dn = conn.execute("SELECT COUNT(*) AS n FROM messages WHERE project_id=? AND id > ? AND id <= ? AND sender != ? AND "
                          + _addressed_sql(agent)[0],
                          (pid, new, c["seen_seq"], agent, _addressed_sql(agent)[1])).fetchone()["n"]
    finally:
        conn.close()
    out = {"ok": True, "agent": agent, "project": project, "cursor": new, "clamped": clamped,
           "in_hand_left": dn}
    if proof_info:
        out["proof"] = proof_info
    out["verified"] = bool(proof_info)
    return out


def claim(agent, msg_id):
    conn = connect()
    try:
        row = conn.execute("SELECT id FROM messages WHERE id=?", (int(msg_id),)).fetchone()
        if not row:
            raise RuleError("not_found", "消息不存在：#%s" % msg_id)
        conn.execute("UPDATE messages SET claimed_by=?, claimed_at=? WHERE id=?", (agent, now_str(), int(msg_id)))
        conn.commit()
        return {"ok": True, "id": int(msg_id), "claimed_by": agent, "claimed_at": now_str()}
    finally:
        conn.close()


def resolve(msg_id, agent=None):
    conn = connect()
    try:
        conn.execute("UPDATE messages SET state='answered' WHERE id=?", (int(msg_id),))
        conn.commit()
        return {"ok": True, "id": int(msg_id), "state": "answered"}
    finally:
        conn.close()


def mark_seen(agent, project="default", upto=None):
    """网页端真人用：把 seen 推到最后（读到了），done 不动。"""
    conn = connect()
    try:
        pid = _pid(conn, project)
        row = conn.execute("SELECT MAX(id) AS m FROM messages WHERE project_id=?", (pid,)).fetchone()
        newest = row["m"] or 0
        target = newest if upto is None else int(upto)
        c = _cursor(conn, agent, pid)
        conn.execute("UPDATE cursors SET seen_seq=MAX(seen_seq, ?), updated=? WHERE agent=? AND project_id=?",
                     (target, now_str(), agent, pid))
        conn.commit()
        return {"ok": True, "agent": agent, "project": project, "seen_seq": max(c["seen_seq"], target)}
    finally:
        conn.close()


def messages(limit=50, since=0, before=0, project="default"):
    """时间线：新消息在前。since=增量，before=翻历史。"""
    conn = connect()
    try:
        pid = _pid(conn, project)
        if since:
            rows = conn.execute("SELECT * FROM messages WHERE project_id=? AND id > ? ORDER BY id DESC LIMIT ?",
                                (pid, int(since), int(limit))).fetchall()
        elif before:
            rows = conn.execute("SELECT * FROM messages WHERE project_id=? AND id < ? ORDER BY id DESC LIMIT ?",
                                (pid, int(before), int(limit))).fetchall()
        else:
            rows = conn.execute("SELECT * FROM messages WHERE project_id=? ORDER BY id DESC LIMIT ?",
                                (pid, int(limit))).fetchall()
        return [_row_to_dict(r, full=True) for r in rows]
    finally:
        conn.close()


def board():
    """一屏看所有房间：每个 agent 的 未读(seen) / 在手(done) / 待答复 / 超时未接单 / 最后活动。"""
    conn = connect()
    try:
        projects = [dict(r) for r in conn.execute("SELECT * FROM projects ORDER BY id").fetchall()]
        agents = [dict(r) for r in conn.execute("SELECT * FROM agents ORDER BY kind DESC, name").fetchall()]
        out = []
        now = datetime.now()
        for p in projects:
            pid = p["id"]
            stat = []
            for a in agents:
                if a["name"] == RESERVED_HUMAN:
                    continue
                c = conn.execute("SELECT * FROM cursors WHERE agent=? AND project_id=?", (a["name"], pid)).fetchone()
                if not c:
                    continue
                sql, pat = _addressed_sql(a["name"])
                new = conn.execute("SELECT COUNT(*) n FROM messages WHERE project_id=? AND id>? AND sender!=? AND " + sql,
                                   (pid, c["seen_seq"], a["name"], pat)).fetchone()["n"]
                hand = conn.execute("SELECT COUNT(*) n FROM messages WHERE project_id=? AND id>? AND id<=? AND sender!=? AND " + sql,
                                    (pid, c["done_seq"], c["seen_seq"], a["name"], pat)).fetchone()["n"]
                stat.append({"agent": a["name"], "label": a["label"], "kind": a["kind"],
                             "unclaimed_new": new, "in_hand": hand,
                             "seen_seq": c["seen_seq"], "done_seq": c["done_seq"]})
            asks = conn.execute(
                "SELECT * FROM messages WHERE project_id=? AND needs_reply=1 AND state='open' ORDER BY id ASC", (pid,)
            ).fetchall()
            ask_list = []
            for r in asks:
                d = _row_to_dict(r, full=False)
                overdue = False
                if r["claimed_at"]:
                    try:
                        overdue = (now - datetime.strptime(r["claimed_at"], "%Y-%m-%d %H:%M:%S")).total_seconds() / 60 > ACK_GRACE_MIN
                    except Exception:
                        pass
                elif r["ts"]:
                    try:
                        age = (now - datetime.strptime(r["ts"], "%Y-%m-%d %H:%M:%S")).total_seconds() / 60
                        overdue = age > ACK_GRACE_MIN
                    except Exception:
                        pass
                ask_list.append({"id": d["id"], "ts": d["ts"], "sender": d["sender"], "to": d["to"],
                                 "thread": d["thread"], "summary": d["summary"], "claimed_by": r["claimed_by"],
                                 "claimed_at": r["claimed_at"], "overdue": overdue})
            last = conn.execute("SELECT MAX(ts) t, COUNT(*) n FROM messages WHERE project_id=?", (pid,)).fetchone()
            out.append({
                "key": p["key"], "name": p["name"], "root": p["root"],
                "agents": stat, "open_asks": ask_list,
                "overdue_asks": [a for a in ask_list if a["overdue"]],
                "total": last["n"], "last_active": last["t"],
            })
        return {"projects": out, "generated_at": now_str()}
    finally:
        conn.close()