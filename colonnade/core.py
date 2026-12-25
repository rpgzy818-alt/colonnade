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
import time
from datetime import datetime
from pathlib import Path

from . import __version__

HOME = Path(os.environ.get("COLON_HOME", Path.home() / ".colonnade"))
DB_PATH = Path(os.environ.get("COLON_DB", str(HOME / "colonnade.db")))

KINDS = ("say", "ask", "handoff", "blocker")
WIRE_OPS = ("claim", "progress", "done", "sync", "handoff", "block", "reopen")
WIRE_MAX_PAYLOAD = 400
STRICT_KINDS = ("ask", "handoff", "blocker")
AGENT_RE = re.compile(r"^@[A-Za-z0-9\u4e00-\u9fa5][A-Za-z0-9_\-\u4e00-\u9fa5]{0,23}$")
# 指针：file.md:120 / §5.6 / #88 / https://...
POINTER_RE = re.compile(
    r"([\w\-./\u4e00-\u9fa5]+\.(?:md|py|js|ts|tsx|jsx|html|json|sql|txt|ya?ml|sh|go|rs|java):\d+"
    r"|§\s*\d[\d.]*|#\d+|https?://\S+)"
)
RESERVED_HUMAN = "@human"

HOME.mkdir(parents=True, exist_ok=True)
PORT_FILE = HOME / "port"


def saved_port():
    """init/up 显式指定过的端口会记在 ~/.colonnade/port，之后不用再带 COLON_PORT。"""
    try:
        v = PORT_FILE.read_text(encoding="utf-8").strip()
        return int(v) if v.isdigit() else None
    except OSError:
        return None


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
    global DB_PATH
    # 每次连接时重读 COLON_DB：避免测试/多进程在导入 core 后才设置环境变量而误写生产库
    DB_PATH = Path(os.environ.get("COLON_DB", str(HOME / "colonnade.db")))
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
  created TEXT NOT NULL,
  archived_at TEXT,
  archived_by TEXT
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

-- 机面通道（wire）：Agent 之间的紧凑信号，不进人类时间线、不占人类红点。
-- 只同步「给谁 / 哪件事 / 什么操作 / 产物指针 + 摘要哈希」，高保真内容留在产物文件里。
CREATE TABLE IF NOT EXISTS wire (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  ts         TEXT NOT NULL,
  project_id INTEGER NOT NULL,
  sender     TEXT NOT NULL,
  to_json    TEXT NOT NULL,
  thread     TEXT NOT NULL,
  op         TEXT NOT NULL,
  ref        TEXT,
  digest     TEXT,
  note       TEXT,
  payload    TEXT
);
CREATE TABLE IF NOT EXISTS wire_cursors (
  agent      TEXT NOT NULL,
  project_id INTEGER NOT NULL,
  ack_seq    INTEGER NOT NULL DEFAULT 0,
  updated    TEXT,
  PRIMARY KEY (agent, project_id)
);
CREATE INDEX IF NOT EXISTS idx_wire_proj ON wire(project_id, id);

-- 房间成员：只有「自己进来过」的 agent 才在名单里；role 是房间内身份，进房先读、必须扮演。
CREATE TABLE IF NOT EXISTS room_members (
  project_id INTEGER NOT NULL,
  agent      TEXT NOT NULL,
  role       TEXT,
  joined     TEXT NOT NULL,
  PRIMARY KEY (project_id, agent)
);

-- 任务结项确认：执行者只能报完成（wire done → review），最终结项由派发人/人确认后落库。
CREATE TABLE IF NOT EXISTS task_closed (
  project_id INTEGER NOT NULL,
  thread     TEXT NOT NULL,
  closed_by  TEXT,
  closed_at  TEXT,
  PRIMARY KEY (project_id, thread)
);

-- 任务元数据：任务号 $N、优先级、手动排序（与消息表解耦，变动只写审计不进消息时间线）
CREATE TABLE IF NOT EXISTS task_meta (
  project_id INTEGER NOT NULL,
  thread     TEXT NOT NULL,
  task_id    INTEGER NOT NULL,
  priority   TEXT NOT NULL DEFAULT 'P2',
  rank       INTEGER NOT NULL DEFAULT 0,
  updated_by TEXT,
  updated_at TEXT,
  version    INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  PRIMARY KEY (project_id, thread),
  UNIQUE (project_id, task_id)
);
CREATE TABLE IF NOT EXISTS task_meta_audit (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  ts         TEXT NOT NULL,
  project_id INTEGER NOT NULL,
  task_id    INTEGER,
  thread     TEXT,
  field      TEXT NOT NULL,
  old        TEXT,
  new        TEXT,
  actor      TEXT
);

-- 全局设置（不分房间）：人的称呼 human_name、看板默认排序 sort_default、桌面通知 notify
CREATE TABLE IF NOT EXISTS settings (
  key     TEXT PRIMARY KEY,
  value   TEXT,
  updated TEXT
);
"""


def _migrate(conn):
    """老库升级：projects 加 watcher / about 列。"""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(projects)").fetchall()}
    if "watcher" not in cols:
        conn.execute("ALTER TABLE projects ADD COLUMN watcher INTEGER NOT NULL DEFAULT 0")
    if "about" not in cols:
        conn.execute("ALTER TABLE projects ADD COLUMN about TEXT")
    if "archived_at" not in cols:
        conn.execute("ALTER TABLE projects ADD COLUMN archived_at TEXT")
    if "archived_by" not in cols:
        conn.execute("ALTER TABLE projects ADD COLUMN archived_by TEXT")


def init_db():
    conn = connect()
    conn.executescript(SCHEMA)
    _migrate(conn)
    now = now_str()
    if not conn.execute("SELECT 1 FROM projects WHERE key='default'").fetchone():
        conn.execute("INSERT INTO projects(key, name, root, created) VALUES(?,?,?,?)",
                     ("default", "大厅", None, now))
    conn.execute("INSERT OR IGNORE INTO agents(name, kind, label, created, last_seen) VALUES(?,?,?,?,?)",
                 (RESERVED_HUMAN, "human", DEFAULT_HUMAN_NAME, now, now))
    # 老库：人的显示名从旧的「我」迁到默认 human；已自定义过的称谓（settings 里有值）不动
    if not conn.execute("SELECT 1 FROM settings WHERE key='human_name'").fetchone():
        conn.execute("UPDATE agents SET label=? WHERE name=? AND (label IS NULL OR label='' OR label='我')",
                     (DEFAULT_HUMAN_NAME, RESERVED_HUMAN))
    conn.commit()
    conn.close()


# ---------------------------------------------------------------- 全局设置 / 人的称呼

DEFAULT_HUMAN_NAME = "human"
HUMAN_NAME_MAX = 20
SORT_MODES = ("latest", "priority", "manual")
NOTIFY_MODES = ("all", "mention", "off")
THEMES = ("light", "dark")
FONT_SIZES = ("s", "m", "l")
DEFAULT_SETTINGS = {
    "human_name": DEFAULT_HUMAN_NAME, "sort_default": "latest",
    "auto_expand": "1",
    "notify_mode": "all", "quiet_start": "", "quiet_end": "",
    "theme": "light", "font_size": "m",
}
HHMM_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _ensure_settings(conn):
    conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT, updated TEXT)")


def get_setting(key, default=None):
    conn = connect()
    try:
        _ensure_settings(conn)
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    finally:
        conn.close()
    if row is None or row["value"] is None:
        return DEFAULT_SETTINGS.get(key, default)
    return row["value"]


def _save_setting(conn, key, value):
    conn.execute(
        "INSERT INTO settings(key, value, updated) VALUES(?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated=excluded.updated",
        (key, str(value), now_str()))


def human_name():
    """人在回廊里的称呼（默认 human）。界面与 Agent 都这么称呼人；技术标识仍是 @human。"""
    v = (get_setting("human_name") or "").strip()
    return v or DEFAULT_HUMAN_NAME


def display_name(agent):
    """展示用名称：人显示成自定义称呼，Agent 原样。"""
    return human_name() if agent == RESERVED_HUMAN else agent


def set_human_name(name):
    """设置人的称呼：留空或 @ 开头都会规整；不能和已登记成员重名。"""
    nm = (name or "").strip()
    if nm.startswith("@"):
        nm = nm[1:].strip()
    if not nm:
        nm = DEFAULT_HUMAN_NAME
    if len(nm) > HUMAN_NAME_MAX:
        raise RuleError("bad_human_name", "称呼最多 %d 个字" % HUMAN_NAME_MAX, "例如：Mr.R、Boss、老王")
    if re.search(r"[\s@<>\"\'`\\/]", nm):
        raise RuleError("bad_human_name", "称呼里不能有空格、@、引号或斜杠", "例如：Mr.R、Boss、老王")
    conn = connect()
    try:
        _ensure_settings(conn)
        row = conn.execute("SELECT name FROM agents WHERE name != ? AND lower(name)=lower(?)",
                           (RESERVED_HUMAN, "@" + nm)).fetchone()
        if row:
            raise RuleError("dup_name", "称呼和已登记成员重名：%s" % row["name"], "换个称呼，避免 @ 提人时混淆")
        _save_setting(conn, "human_name", nm)
        conn.execute(
            "INSERT INTO agents(name, kind, label, created, last_seen) VALUES(?,?,?,?,?) "
            "ON CONFLICT(name) DO UPDATE SET label=excluded.label, last_seen=excluded.last_seen",
            (RESERVED_HUMAN, "human", nm, now_str(), now_str()))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "human_name": nm}


def get_settings():
    """全局设置一览（给 WebUI / CLI 用）。"""
    conn = connect()
    try:
        _ensure_settings(conn)
        rows = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings").fetchall()}
    finally:
        conn.close()
    hnm = (rows.get("human_name") or "").strip() or DEFAULT_HUMAN_NAME
    sort = rows.get("sort_default") if rows.get("sort_default") in SORT_MODES else "latest"
    # 通知模式：新键 notify_mode；兼容 0.1.30 早先的布尔键 notify
    nmode = rows.get("notify_mode")
    if nmode not in NOTIFY_MODES:
        legacy = rows.get("notify")
        nmode = "all" if (legacy is None or legacy == "1") else "off"
    qs = rows.get("quiet_start") or ""
    qe = rows.get("quiet_end") or ""
    if not (HHMM_RE.match(qs) and HHMM_RE.match(qe)):
        qs, qe = "", ""   # 静音时段要两个时间都填才生效
    theme = rows.get("theme") if rows.get("theme") in THEMES else "light"
    fsize = rows.get("font_size") if rows.get("font_size") in FONT_SIZES else "m"
    return {"human_name": hnm, "sort_default": sort,
            "auto_expand": (rows.get("auto_expand", "1") != "0"),
            "notify_mode": nmode, "notify": nmode != "off",
            "quiet_start": qs, "quiet_end": qe,
            "theme": theme, "font_size": fsize,
            "version": __version__, "home": str(HOME)}


def _truthy(v):
    return v in (True, 1, "1", "true", "on", "yes")


def update_settings(payload):
    """更新全局设置（只改传入的字段）。

    可改字段：human_name / sort_default / auto_expand / notify_mode（all·mention·off，兼容旧 notify 布尔）
    / quiet_start / quiet_end（HH:MM，两个都填才生效）/ theme（light·dark）/ font_size（s·m·l）。
    """
    payload = payload or {}
    if "human_name" in payload and payload["human_name"] is not None:
        set_human_name(payload["human_name"])
    updates = {}
    if "sort_default" in payload and payload["sort_default"] is not None:
        v = str(payload["sort_default"]).strip()
        if v not in SORT_MODES:
            raise RuleError("bad_sort", "默认排序只能是 latest / priority / manual",
                            "可选：最新动态 latest、优先级 priority、手动排序 manual")
        updates["sort_default"] = v
    if "auto_expand" in payload and payload["auto_expand"] is not None:
        updates["auto_expand"] = "1" if _truthy(payload["auto_expand"]) else "0"
    if "notify_mode" in payload and payload["notify_mode"] is not None:
        v = str(payload["notify_mode"]).strip()
        if v not in NOTIFY_MODES:
            raise RuleError("bad_notify", "通知模式只能是 all / mention / off",
                            "可选：全部新消息 all、只提醒 @我 mention、关闭 off")
        updates["notify_mode"] = v
    elif "notify" in payload and payload["notify"] is not None:
        updates["notify_mode"] = "all" if _truthy(payload["notify"]) else "off"
    for k, label in (("quiet_start", "静音开始时间"), ("quiet_end", "静音结束时间")):
        if k in payload and payload[k] is not None:
            v = str(payload[k]).strip()
            if v and not HHMM_RE.match(v):
                raise RuleError("bad_quiet", "%s格式不对，要 HH:MM（如 22:30），留空=不静音" % label)
            updates[k] = v
    if "theme" in payload and payload["theme"] is not None:
        v = str(payload["theme"]).strip()
        if v not in THEMES:
            raise RuleError("bad_theme", "主题只能是 light / dark")
        updates["theme"] = v
    if "font_size" in payload and payload["font_size"] is not None:
        v = str(payload["font_size"]).strip()
        if v not in FONT_SIZES:
            raise RuleError("bad_font", "字号只能是 s / m / l")
        updates["font_size"] = v
    if updates:
        conn = connect()
        try:
            _ensure_settings(conn)
            for k, v in updates.items():
                _save_setting(conn, k, v)
            conn.commit()
        finally:
            conn.close()
    return get_settings()


# ---------------------------------------------------------------- 项目

def slugify(text):
    s = re.sub(r"[^A-Za-z0-9\u4e00-\u9fa5]+", "-", (text or "").strip().lower()).strip("-")
    if not s:
        raise RuleError("bad_project", "项目 key 不能为空")
    if not re.match(r"^[a-z0-9\u4e00-\u9fa5][a-z0-9\u4e00-\u9fa5\-]{0,31}$", s):
        raise RuleError("bad_project", "项目 key 只能用字母/数字/中文/连字符，最长 32 位", "例：qdh、stellar、xm-sleep")
    return s


def add_project(key, name=None, root=None, about=None):
    key = slugify(key)
    conn = connect()
    row = conn.execute("SELECT * FROM projects WHERE key=?", (key,)).fetchone()
    if row:
        conn.execute("UPDATE projects SET name=COALESCE(?,name), root=COALESCE(?,root), about=COALESCE(?,about) WHERE key=?",
                     (name, root, about, key))
        conn.commit()
        conn.close()
        return get_project(key)
    conn.execute("INSERT INTO projects(key, name, root, about, created) VALUES(?,?,?,?,?)",
                 (key, name or key, root, about, now_str()))
    conn.commit()
    conn.close()
    return get_project(key)


def update_project(key, name=None, new_key=None, root=None, about=None, watcher=None):
    """改房间信息：名称 / key / 目录 / 简介 / watcher 开关。改 key 时一并搬迁该房间的消息、游标、成员。"""
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM projects WHERE key=?", (key,)).fetchone()
        if not row:
            raise RuleError("no_project", "项目不存在：%s" % key)
        pid = row["id"]
        nk = slugify(new_key) if new_key and new_key != key else key
        if nk != "default" and row["key"] == "default":
            raise RuleError("reserved", "大厅（default）的 key 不能改名")
        if nk != key and conn.execute("SELECT 1 FROM projects WHERE key=?", (nk,)).fetchone():
            raise RuleError("dup_key", "key 已被占用：%s" % nk)
        conn.execute("UPDATE projects SET key=?, name=COALESCE(?,name), root=COALESCE(?,root), about=COALESCE(?,about), watcher=COALESCE(?,watcher) WHERE id=?",
                     (nk, name or None, root, about, None if watcher is None else int(bool(watcher)), pid))
        conn.commit()
        return get_project(nk)
    finally:
        conn.close()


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


# ---------------------------------------------------------------- 房间归档 / 恢复 / 删除 / 导出

def _active_or_raise(conn, pid):
    """房间已归档（关闭）时，Agent 一律停读停写；人恢复后再继续。"""
    r = conn.execute("SELECT key, archived_at FROM projects WHERE id=?", (pid,)).fetchone()
    if r and r["archived_at"]:
        raise RuleError("room_archived", "房间「%s」已关闭（归档），Agent 停止读写" % r["key"],
                        "由房主在回廊恢复房间后再继续；历史内容可在归档区只读查看/导出")


def archive_project(key, actor=None):
    """关闭（归档）房间：Agent 停读停写、watcher 关、游标冻结；可恢复。大厅不可归档。"""
    conn = connect()
    try:
        if key == "default":
            raise RuleError("can_not_archive", "大厅（default）不能关闭归档")
        row = conn.execute("SELECT * FROM projects WHERE key=?", (key,)).fetchone()
        if not row:
            raise RuleError("no_project", "项目不存在：%s" % key)
        if row["archived_at"]:
            return {"ok": True, "key": key, "archived": True, "already": True,
                    "archived_at": row["archived_at"], "archived_by": row["archived_by"]}
        ts, who = now_str(), (actor or RESERVED_HUMAN)
        conn.execute("UPDATE projects SET archived_at=?, archived_by=?, watcher=0 WHERE id=?",
                     (ts, who, row["id"]))
        conn.commit()
        return {"ok": True, "key": key, "archived": True, "already": False,
                "archived_at": ts, "archived_by": who}
    finally:
        conn.close()


def restore_project(key, actor=None):
    """恢复（重新放出）已归档房间；游标与历史保持原样。"""
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM projects WHERE key=?", (key,)).fetchone()
        if not row:
            raise RuleError("no_project", "项目不存在：%s" % key)
        if not row["archived_at"]:
            return {"ok": True, "key": key, "archived": False, "already": True}
        conn.execute("UPDATE projects SET archived_at=NULL, archived_by=NULL WHERE id=?", (row["id"],))
        conn.commit()
        return {"ok": True, "key": key, "archived": False, "already": False}
    finally:
        conn.close()


def delete_project(key, confirm=False):
    """永久删除已归档房间（不可逆）：级联清掉该房间全部数据；大厅不可删。"""
    conn = connect()
    try:
        if key == "default":
            raise RuleError("can_not_delete", "大厅（default）不能删除")
        row = conn.execute("SELECT * FROM projects WHERE key=?", (key,)).fetchone()
        if not row:
            raise RuleError("no_project", "项目不存在：%s" % key)
        if not row["archived_at"]:
            raise RuleError("not_archived", "房间「%s」还在使用中，先关闭（归档）才能永久删除" % key,
                            "先 colon project archive %s，归档区里再删" % key)
        if confirm is not True:
            raise RuleError("need_confirm", "永久删除不可逆：会清空该房间全部消息、任务、成员与游标",
                            "确认后传 confirm=true（CLI 加 --yes）")
        pid = row["id"]
        counts = {}
        for tbl in ("messages", "cursors", "wire", "wire_cursors", "room_members",
                    "task_closed", "task_meta", "task_meta_audit"):
            try:
                c = conn.execute("DELETE FROM %s WHERE project_id=?" % tbl, (pid,))
                counts[tbl] = c.rowcount
            except sqlite3.OperationalError:
                counts[tbl] = 0
        conn.execute("DELETE FROM projects WHERE id=?", (pid,))
        conn.commit()
        return {"ok": True, "key": key, "deleted": True, "counts": counts}
    finally:
        conn.close()


def export_room_md(key):
    """把房间全部文字记录导出为 Markdown（按任务分组时间线）。不导出图片与附件文件。"""
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM projects WHERE key=?", (key,)).fetchone()
        if not row:
            raise RuleError("no_project", "项目不存在：%s" % key)
        pid = row["id"]
        proj = dict(row)
        msgs = [_row_to_dict(r, full=True) for r in conn.execute(
            "SELECT * FROM messages WHERE project_id=? ORDER BY id ASC", (pid,)).fetchall()]
        wires = [_wire_row(r) for r in conn.execute(
            "SELECT * FROM wire WHERE project_id=? ORDER BY id ASC", (pid,)).fetchall()]
    finally:
        conn.close()
    d = tasks(key)
    task_by_thread = {t["thread"]: t for t in d["tasks"]}
    hname = human_name()

    def _dn(a):
        return hname if a == RESERVED_HUMAN else a

    lines = ["# 回廊 Colonnade · 房间会话记录导出", ""]
    lines.append("- 房间：%s（%s）" % (proj.get("name") or key, key))
    lines.append("- 导出时间：%s" % now_str())
    lines.append("- 房间状态：%s" % ("已关闭（归档）" if proj.get("archived_at") else "使用中"))
    lines.append("- 内容范围：仅文字记录（消息与协作信号）；**不导出图片与附件文件**，相关位置仅保留路径指针。")
    lines.append("")
    lines.append("## 一、任务一览")
    lines.append("")
    lines.append("| 任务号 | 优先级 | 状态 | 标题 | 负责人 |")
    lines.append("|---|---|---|---|---|")
    for t in d["tasks"]:
        lines.append("| $%s | %s | %s | %s | %s |" % (
            t.get("task_id") or "-", t.get("priority") or "P2", t.get("status_label") or t.get("status"),
            (t.get("title") or "").replace("|", "\\|"), t.get("owner") or "—"))
    if not d["tasks"]:
        lines.append("| — | — | — | （暂无任务） | — |")
    lines.append("")
    lines.append("## 二、消息与协作信号时间线")
    lines.append("")
    by_thread = {}
    for m in msgs:
        by_thread.setdefault(m.get("thread") or "", {"msgs": [], "wires": []})["msgs"].append(m)
    for w in wires:
        by_thread.setdefault(w.get("thread") or "", {"msgs": [], "wires": []})["wires"].append(w)
    ordered = [t["thread"] for t in d["tasks"] if t["thread"] in by_thread]
    for th in by_thread:
        if th not in ordered:
            ordered.append(th)
    for th in ordered:
        g = by_thread[th]
        tinfo = task_by_thread.get(th) or {}
        head = th if th else "（未分任务）"
        if tinfo.get("task_id"):
            head = "$%s · %s" % (tinfo["task_id"], head)
        lines.append("### %s" % head)
        lines.append("")
        items = [("m", m.get("ts") or "", m.get("id") or 0, m) for m in g["msgs"]] + \
                [("w", w.get("ts") or "", 0, w) for w in g["wires"]]
        items.sort(key=lambda x: (x[1], 0 if x[0] == "m" else 1, x[2]))
        for kind, _ts, _id, it in items:
            if kind == "m":
                to = " ".join(_dn(x) for x in (it.get("to") or [])) or "（公共信息）"
                lines.append("- **#%s** %s · %s → %s（%s）" % (
                    it.get("id"), it.get("ts"), _dn(it.get("sender")), to, it.get("kind")))
                for ln in (it.get("body") or "").splitlines() or [""]:
                    lines.append("  > %s" % ln)
            else:
                extra = " · ".join(x for x in [("ref=%s" % it.get("ref")) if it.get("ref") else "",
                                               ("note=%s" % it.get("note")) if it.get("note") else ""] if x)
                lines.append("- *[协作信号 #%s]* %s · %s → %s · **%s**%s" % (
                    it.get("id"), it.get("ts"), _dn(it.get("sender")), " ".join(_dn(x) for x in (it.get("to") or [])),
                    it.get("op"), (" · " + extra) if extra else ""))
        lines.append("")
    return {"ok": True, "key": key, "room": proj.get("name") or key,
            "filename": "%s-会话记录-%s.md" % (key, time.strftime("%Y%m%d-%H%M")),
            "markdown": "\n".join(lines).rstrip() + "\n",
            "messages": len(msgs), "wires": len(wires),
            "note": "仅文字记录，不含图片与附件文件"}


# ---------------------------------------------------------------- 上下文体量提醒 / 交接卡 / 开场词（$6 二期）

CTX_THREAD_MSGS = _env_int("COLON_CTX_THREAD_MSGS", 60)
CTX_THREAD_CHARS = _env_int("COLON_CTX_THREAD_CHARS", 20000)
CTX_ROOM_MSGS = _env_int("COLON_CTX_ROOM_MSGS", 90)
CTX_ROOM_CHARS = _env_int("COLON_CTX_ROOM_CHARS", 30000)
CTX_LABELS = {"ok": "正常", "yellow": "会话有点长了，可准备交接", "orange": "建议新开会话"}
CTX_NOTE = "按房间可见消息条数/字数统计，是体量代理指标，不是模型实际 token"


def _handoff_baseline(conn, pid, thread=None):
    """最近一次 handoff 的 (after_msg_id, ts)。新数据按消息 id 游标比（避免同秒歧义），老数据退回按时间比。"""
    if thread:
        row = conn.execute(
            "SELECT ts, payload FROM wire WHERE project_id=? AND thread=? AND op='handoff' ORDER BY id DESC LIMIT 1",
            (pid, thread)).fetchone()
    else:
        row = conn.execute(
            "SELECT ts, payload FROM wire WHERE project_id=? AND op='handoff' ORDER BY id DESC LIMIT 1",
            (pid,)).fetchone()
    if not row:
        return None, ""
    after = None
    try:
        p = json.loads(row["payload"] or "{}")
        if isinstance(p, dict) and p.get("after_msg_id") is not None:
            after = int(p["after_msg_id"])
    except Exception:
        after = None
    return after, row["ts"] or ""


def _count_since(msgs, after_id, base_ts):
    """统计基线之后新增消息的条数与字数（优先按 id 游标，否则按时间）。"""
    if after_id is not None:
        sel = [m for m in msgs if int(m.get("id") or 0) > after_id]
    else:
        sel = [m for m in msgs if (m.get("ts") or "") > (base_ts or "")]
    return {"messages": len(sel), "chars": sum(len(m.get("body") or "") for m in sel)}


def _room_since_handoff(conn, pid):
    """距最近一次 wire handoff（或建房）以来的房间新增消息条数与字数；handoff 后重置基线。"""
    after, base_ts = _handoff_baseline(conn, pid, None)
    if after is not None:
        r = conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(LENGTH(body)),0) AS c FROM messages WHERE project_id=? AND id > ?",
            (pid, after)).fetchone()
    else:
        r = conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(LENGTH(body)),0) AS c FROM messages WHERE project_id=? AND ts > ?",
            (pid, base_ts)).fetchone()
    return {"messages": r["n"], "chars": r["c"], "baseline_ts": base_ts or None}


def _thread_owner(conn, pid, thread, tinfo):
    """负责人：任务 owner → 该线程历史收件人里的具名 Agent 兜底 → @agent。返回 (owner, role)。"""
    owner = tinfo.get("owner") or ""
    if not owner or owner == "@agent":
        for rr in conn.execute(
                "SELECT to_json FROM messages WHERE project_id=? AND thread=? ORDER BY id ASC",
                (pid, thread)).fetchall():
            try:
                tos = json.loads(rr["to_json"] or "[]")
            except Exception:
                tos = []
            pick = [x for x in tos if x not in (RESERVED_HUMAN, "@all")]
            if pick:
                owner = pick[0]
                break
    owner = owner or "@agent"
    role = ""
    if owner != "@agent":
        rr = conn.execute("SELECT role FROM room_members WHERE project_id=? AND agent=?",
                          (pid, owner)).fetchone()
        role = (rr["role"] if rr else "") or ""
    return owner, role


def _brief_default_path(row, task_id):
    key = row.get("key") or "default"
    root = (row.get("root") or "").strip()
    base = (Path(root).expanduser() / "handoffs") if root else (HOME / "handoffs" / key)
    return base / ("task-%s-%s.md" % (task_id, time.strftime("%Y-%m-%d")))


def generate_brief(project="default", ref="", out=None):
    """生成一页「接棒单」：机器自动填好，不用人填写。怎么来房间 / 怎么接任务 / 最近进展 / 先做什么。"""
    conn = connect()
    try:
        pid = _pid(conn, project)
        prow = dict(conn.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone())
        _sync_task_meta(conn, pid)
        trow = _resolve_task_ref(conn, pid, ref)
        thread = trow["thread"]
        msgs = [_row_to_dict(r, full=True) for r in conn.execute(
            "SELECT * FROM messages WHERE project_id=? AND thread=? ORDER BY id ASC", (pid, thread)).fetchall()]
        wires = [_wire_row(r) for r in conn.execute(
            "SELECT * FROM wire WHERE project_id=? AND thread=? ORDER BY id ASC", (pid, thread)).fetchall()]
        conn.commit()
    finally:
        conn.close()
    tinfo = next((t for t in tasks(project)["tasks"] if t["thread"] == thread), {})
    conn = connect()
    try:
        owner, role = _thread_owner(conn, pid, thread, tinfo)
    finally:
        conn.close()
    path = Path(out).expanduser() if out else _brief_default_path(prow, trow["task_id"])
    tid = trow["task_id"]
    if msgs:
        last = msgs[-1]
        last_line = "#%s · %s · %s：%s" % (last.get("id"), (last.get("ts") or "")[5:16], last.get("sender"),
                                           (last.get("summary") or "")[:60])
    else:
        last_line = "（暂无消息）"
    open_asks = [m for m in msgs if m.get("kind") == "ask" and m.get("state") == "open" and m.get("needs_reply")]
    ask_line = "、".join("#%s（%s 发）" % (m.get("id"), m.get("sender")) for m in open_asks[:5]) or "无"
    last_w = wires[-1] if wires else None
    wire_line = ("%s · %s · %s%s" % (last_w.get("op"), last_w.get("sender"), (last_w.get("ts") or "")[5:16],
                                     (" · " + (last_w.get("note") or last_w.get("ref") or "")) if (last_w.get("note") or last_w.get("ref")) else "")
                 if last_w else "无")
    who = owner + ("（%s）" % role if role else "")
    parts = [
        "# 接棒单 · $%s %s（%s）" % (tid, thread, time.strftime("%Y-%m-%d")),
        "",
        "> 回廊自动生成，拿来就能接，不用填写。",
        "",
        "## 怎么来这个房间",
        "- 房间 key：`%s`（回廊房间，不是文件夹）" % project,
        "- 第一条命令：`./bin/colon --project %s whoami --as @你的名字`（同机多 Agent 共用默认身份，一律显式署名）" % project,
        "- 还不是成员就先加入：`./bin/colon --project %s join @你的名字 --role \"职责\"`" % project,
        "",
        "## 怎么接这个任务",
        "- 任务号：`$%s`　线程：%s" % (tid, thread),
        "- 负责人：%s　状态：%s" % (who, tinfo.get("status_label") or "—"),
        "",
        "## 最近进展（自动摘）",
        "- 最近消息：%s" % last_line,
        "- 还没回复的提问：%s" % ask_line,
        "- 最近机面信号：%s" % wire_line,
        "",
        "## 第一步",
        "- 先跑：`./bin/colon --project %s take $%s --as @你的名字`（认领 + 清掉你名下旧未读 + 在本任务下回一句「已经成功接力，可以继续干活」+ 房间 watcher 开就自动挂 + 已完结任务会被拒；--as 必须写成你自己的回廊名字，同机多 Agent 不写会记到别人名下）" % (project, tid),
        "- 然后接着干这个线程没做完的活；要看历史再 `read <#id>`，别把整页贴进对话。",
        "- 生成时间：%s" % now_str(),
        "",
    ]
    md = "\n".join(parts)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(md, encoding="utf-8")
    return {"ok": True, "task_id": tid, "thread": thread, "path": str(path),
            "markdown": md, "messages": len(msgs), "wires": len(wires), "owner": owner}


def resume_text(project="default", ref="", card=None):
    """生成新会话开场白（复制即用）：take 接手 → 接着干没做完的活。"""
    conn = connect()
    try:
        pid = _pid(conn, project)
        prow = dict(conn.execute("SELECT * FROM projects WHERE id=?", (pid,)).fetchone())
        _sync_task_meta(conn, pid)
        trow = _resolve_task_ref(conn, pid, ref)
        conn.commit()
    finally:
        conn.close()
    tid, thread = trow["task_id"], trow["thread"]
    tinfo = next((t for t in tasks(project)["tasks"] if t["thread"] == thread), {})
    conn = connect()
    try:
        owner, role = _thread_owner(conn, pid, thread, tinfo)
    finally:
        conn.close()
    default_card = _brief_default_path(prow, tid)
    card_path = card or (str(default_card) if default_card.exists()
                         else "<接棒单路径：先运行 colon brief $%s>" % tid)
    lines = [
        "你在回廊「%s」房间接任务 $%s「%s」。谁要新开会话都可以粘这段话，粘的人就是接棒人。" % (project, tid, thread),
        "跑这条命令：./bin/colon --project %s take $%s --as @你的名字（把 @你的名字 换成你自己的回廊名字；同一台机器上多个 Agent 共用默认身份，不带 --as 会记到别人名下）" % (project, tid),
        "take 会自动认领、清掉旧未读，并在本任务下回一句「已经成功接力，可以继续干活」；接着干没做完的活，已完结的任务忽略。",
        "接棒单（有需要再看）：%s" % card_path,
    ]
    return {"ok": True, "task_id": tid, "thread": thread, "owner": owner,
            "card_path": card_path, "text": "\n".join(lines) + "\n"}


def task_handoff(project="default", ref=""):
    """「复制接棒话术」用：生成接棒单 + 返回可直接粘贴的开场白。不写 handoff、不动基线——
    只有新会话 Agent 到场执行 take 才认领并重置（只点了复制、新会话还没 take，提示继续亮）。"""
    conn = connect()
    try:
        pid = _pid(conn, project)
        _active_or_raise(conn, pid)
        _sync_task_meta(conn, pid)
        trow = _resolve_task_ref(conn, pid, ref)
        conn.commit()
    finally:
        conn.close()
    tid, thread = trow["task_id"], trow["thread"]
    br = generate_brief(project=project, ref="$%s" % tid)
    rs = resume_text(project=project, ref="$%s" % tid, card=br["path"])
    return {"ok": True, "task_id": tid, "thread": thread, "owner": rs["owner"],
            "card_path": br["path"], "text": rs["text"]}


def take_task(project="default", ref="", agent=""):
    """新会话 Agent 到场接棒（colon take $N / POST /api/task/take）：认领 + 生成接棒单 + 写 handoff 基线
    → 换班提醒立刻归零；返回任务摘要与上回廊指引。"""
    agent = (agent or "").strip()
    if not agent:
        raise RuleError("no_agent", "要说明是谁来接棒",
                        "形如：colon --as @doubao --project colonnade take $6")
    conn = connect()
    try:
        check_agent(conn, agent, "agent")
        pid = _pid(conn, project)
        _active_or_raise(conn, pid)
        if not _is_member(conn, pid, agent):
            raise RuleError("not_member", "%s 还没加入房间「%s」，不能接棒" % (agent, project),
                            "先加入房间：colon join %s --project %s" % (agent, project))
        _sync_task_meta(conn, pid)
        trow = _resolve_task_ref(conn, pid, ref)
        thread = trow["thread"]
        if conn.execute("SELECT 1 FROM task_closed WHERE project_id=? AND thread=?", (pid, thread)).fetchone():
            raise RuleError("task_done", "这个任务已经完结，不用接棒",
                            "已完结的任务只读可查，别再 take；接手一件还在办的事就好")
        cur = conn.execute(
            "UPDATE messages SET claimed_by=?, claimed_at=? WHERE project_id=? AND thread=? "
            "AND kind='ask' AND state='open' AND needs_reply=1 AND claimed_by IS NULL",
            (agent, now_str(), pid, thread))
        claimed_n = cur.rowcount
        conn.commit()
        max_id = conn.execute(
            "SELECT COALESCE(MAX(id),0) AS m FROM messages WHERE project_id=?", (pid,)).fetchone()["m"]
        unread_left = _count(conn, agent, pid, _cursor(conn, agent, pid)["seen_seq"])
        watcher_on = bool(conn.execute("SELECT watcher FROM projects WHERE id=?", (pid,)).fetchone()["watcher"])
        # 接棒即清账：旧消息由接棒单承接，把该 Agent 的 seen/done 游标推到当前，
        # 免得新会话一进来满屏红点、又不知道该不该再读一遍。
        if unread_left:
            conn.execute(
                "UPDATE cursors SET seen_seq=?, done_seq=?, updated=? WHERE agent=? AND project_id=?",
                (max_id, max_id, now_str(), agent, pid))
            conn.execute("UPDATE agents SET last_seen=? WHERE name=?", (now_str(), agent))
            conn.commit()
    finally:
        conn.close()
    tid = trow["task_id"]
    cleared_to = max_id
    br = generate_brief(project=project, ref="$%s" % tid)
    # 接力者在台前留一句人话，人不用猜"谁接上了、从哪继续"
    try:
        send(agent, [RESERVED_HUMAN],
             "已经成功接力，可以继续干活。$%s 现在由 %s 接手；旧未读已清到 #%s；watcher 房间%s。" % (
                 tid, agent, cleared_to, "开，已挂" if watcher_on else "关，不挂"),
             kind="say", thread=thread, project=project)
    except RuleError:
        pass
    conn = connect()
    try:
        max_id = conn.execute(
            "SELECT COALESCE(MAX(id),0) AS m FROM messages WHERE project_id=?",
            (_pid(conn, project),)).fetchone()["m"]
    finally:
        conn.close()
    wire_post(agent, [RESERVED_HUMAN], thread, "handoff", ref=br["path"],
              note="接棒：take $%s" % tid, payload={"after_msg_id": max_id}, project=project)
    tinfo = next((t for t in tasks(project)["tasks"] if t["thread"] == thread), {})
    lines = [
        "已接棒 $%s「%s」（%s）｜负责人：%s" % (tid, thread, tinfo.get("status_label") or "—", agent),
        ("旧未读已清到 #%s（%d 条，历史仍可查）" % (cleared_to, unread_left)) if unread_left else "没有积压未读",
        "已在任务下回了一句「已经成功接力，可以继续干活」",
        "watcher：房间%s" % ("开，已在挂" if watcher_on else "关，不挂；需要唤醒时等人发「1」"),
        "接棒单：%s" % br["path"],
    ]
    return {"ok": True, "task_id": tid, "thread": thread, "owner": agent,
            "card_path": br["path"], "claimed": claimed_n, "watcher_on": watcher_on,
            "auto_ack_upto": cleared_to, "text": "\n".join(lines) + "\n"}


# ---------------------------------------------------------------- 成员

def join(name, kind="agent", label=None, project=None, role=None):
    """成员自己进来登记。带 project 即同时加入该房间（可带房间内身份 role）。"""
    if not AGENT_RE.match(name or ""):
        raise RuleError("bad_name", "名字不合法：%r" % name, "形如 @claude / @trae / @qwen，@ 开头，2-24 位字母数字中文连字符")
    if name == RESERVED_HUMAN and kind != "human":
        raise RuleError("reserved", "@human 是保留给网页端真人的身份，agent 请换个名字")
    if kind != "human" and name.lstrip("@").casefold() == human_name().casefold():
        raise RuleError("reserved", "@%s 是人在回廊里的称呼，agent 请换个名字" % human_name())
    role = (role or "").strip() or None
    if role and len(role) > 40:
        raise RuleError("bad_role", "房间内身份最多 40 字")
    conn = connect()
    try:
        conn.execute(
            "INSERT INTO agents(name, kind, label, created, last_seen) VALUES(?,?,?,?,?) "
            "ON CONFLICT(name) DO UPDATE SET label=COALESCE(excluded.label, agents.label), last_seen=excluded.last_seen",
            (name, kind, label or name.lstrip("@"), now_str(), now_str()),
        )
        if project:
            pid = _pid(conn, project)
            _active_or_raise(conn, pid)
            conn.execute(
                "INSERT INTO room_members(project_id, agent, role, joined) VALUES(?,?,?,?) "
                "ON CONFLICT(project_id, agent) DO UPDATE SET role=COALESCE(excluded.role, room_members.role)",
                (pid, name, role, now_str()),
            )
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "name": name, "kind": kind, "label": label or name.lstrip("@"),
            "project": project, "role": role}


def list_agents():
    conn = connect()
    rows = [dict(r) for r in conn.execute("SELECT * FROM agents ORDER BY kind DESC, name").fetchall()]
    conn.close()
    return rows


def room_members(project="default"):
    """房间成员名单（只含自己 join 进来的；不含 @human）。"""
    conn = connect()
    try:
        pid = _pid(conn, project)
        rows = conn.execute(
            "SELECT m.agent, m.role, m.joined, a.kind, a.label, a.last_seen FROM room_members m "
            "JOIN agents a ON a.name=m.agent WHERE m.project_id=? ORDER BY m.joined, m.agent", (pid,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def set_role(project, agent, role):
    role = (role or "").strip() or None
    if role and len(role) > 40:
        raise RuleError("bad_role", "房间内身份最多 40 字")
    conn = connect()
    try:
        pid = _pid(conn, project)
        cur = conn.execute("UPDATE room_members SET role=? WHERE project_id=? AND agent=?", (role, pid, agent))
        if cur.rowcount == 0:
            raise RuleError("not_member", "%s 不在这个房间的成员里" % agent, "让对方先加入：colon join %s --project %s" % (agent, project))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "project": project, "agent": agent, "role": role}


def remove_member(project, agent):
    conn = connect()
    try:
        pid = _pid(conn, project)
        cur = conn.execute("DELETE FROM room_members WHERE project_id=? AND agent=?", (pid, agent))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "project": project, "agent": agent, "removed": cur.rowcount}


def _is_member(conn, pid, agent):
    if agent == RESERVED_HUMAN:
        return True
    return bool(conn.execute("SELECT 1 FROM room_members WHERE project_id=? AND agent=?", (pid, agent)).fetchone())


def check_agent(conn, name, field="agent"):
    if not name or not AGENT_RE.match(name):
        raise RuleError("bad_identity", "%s 不合法：%r" % (field, name),
                        "身份用 --as @name，或 export COLON_AGENT=@name，或 colon join @name")
    row = conn.execute("SELECT name FROM agents WHERE name=?", (name,)).fetchone()
    if not row:
        raise RuleError("unregistered", "身份还没登记：%s" % name,
                        "先执行：colon join %s" % name)
    return name


def _check_to(conn, to, pid=None, allow_public=False):
    if isinstance(to, str):
        to = [t.strip() for t in re.split(r"[,，\s]+", to) if t.strip()]
    to = [t.strip() for t in (to or [])]
    if not to:
        if allow_public:
            return []
        to = ["@all"]
    out = []
    h_alias = "@" + human_name().casefold()
    for t in to:
        if t == "@all":
            out.append(t)
            continue
        # 人的称呼别名：写 @Mr.R 等价于 @human（怎么称呼人，就怎么写都能叫到人）
        if t.casefold() == h_alias:
            t = RESERVED_HUMAN
        if not AGENT_RE.match(t):
            raise RuleError("bad_to", "收件人不合法：%s" % t)
        if not conn.execute("SELECT 1 FROM agents WHERE name=?", (t,)).fetchone():
            raise RuleError("unknown_to", "收件人不在回廊里：%s" % t,
                            "让对方先加入本房间：colon join %s --project <房间key>，或写成 @all" % t)
        if pid is not None and not _is_member(conn, pid, t):
            raise RuleError("not_member", "%s 还没加入这个房间" % t,
                            "成员名单只认自己进来的：让对方执行 colon join %s --project <房间key> --role \"身份\"；或写成 @all" % t)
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

def _normalize_thread_ref(thread, project="default"):
    """把 $12 别名解析成本项目的规范 thread；未知/跨房间直接报错，不新建线程。"""
    thread = (thread or "").strip()
    # `$12` 与裸 `12` 都按任务号解析成规范线程（裸数字沿用 read/ack 的习惯，也顺手堵住
    # 「数字被当成新线程名」这条幽灵任务来源）；解析不出来直接报错，绝不新建线程。
    if thread and re.match(r"^\$?\d+$", thread):
        conn_t = connect()
        try:
            pid_t = _pid(conn_t, project)
            _sync_task_meta(conn_t, pid_t)
            thread = _resolve_task_ref(conn_t, pid_t, thread)["thread"]
            conn_t.commit()
        finally:
            conn_t.close()
    return thread or None


def send(sender, to, body="", kind="say", thread=None, project="default", refs=None,
         needs_reply=None, summary=None, force=False, meta=None):
    body = (body or "").strip()
    if kind not in KINDS:
        kind = "say"
    thread = _normalize_thread_ref(thread, project)
    if thread and _is_junk_thread(thread):
        raise RuleError(
            "thread_numeric", "线程名不能是纯数字：%s（那会被当成一个任务挂上看板）" % thread,
            "挂到已有任务用 --thread 12（等价 $12，会解析成它的规范线程）；"
            "新话题请写一句短标题，如 --thread 幽灵bug")
    # 墙上的规矩约束 AI，不刁难人：@human 派活/回话不要求指针与 thread
    if sender == RESERVED_HUMAN and not force:
        force = True
    validate_message(kind, thread, body, refs, force)
    conn = connect()
    try:
        check_agent(conn, sender, "sender")
        pid = _pid(conn, project)
        _active_or_raise(conn, pid)
        if sender != RESERVED_HUMAN and not _is_member(conn, pid, sender):
            raise RuleError("not_member", "%s 还没加入房间「%s」，不能发言" % (sender, project),
                            "先加入房间：colon join %s --project %s" % (sender, project))
        to = _check_to(conn, to, pid, allow_public=True)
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
        if thread:
            _sync_task_meta(conn, pid)  # 新 thread 首次出现即分配 $任务号；幂等
        resolved = 0
        # 实践规则：人在某个 thread 里回了话，就视为已经答复了这件事里等他的 ask（待你拍板随之结清）
        # 注意排除本条新消息：否则 to 里带 @human 的派单 ask 会把自己标成 answered
        if sender == RESERVED_HUMAN and thread:
            cur2 = conn.execute(
                "UPDATE messages SET state='answered' WHERE project_id=? AND thread=? AND needs_reply=1 AND state='open' AND to_json LIKE '%\"@human\"%' AND id != ?",
                (pid, thread, new_id))
            resolved = cur2.rowcount
        conn.commit()
    finally:
        conn.close()
    out = {"ok": True, "id": new_id, "ts": now_str(), "to": to, "project": project}
    if resolved:
        out["resolved"] = resolved
    return out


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
        _active_or_raise(conn, pid)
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
        _active_or_raise(conn, pid)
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
        since = _room_since_handoff(conn, pid)
    finally:
        conn.close()
    hint = None
    if since["messages"] > CTX_ROOM_MSGS or since["chars"] > CTX_ROOM_CHARS:
        hint = {"level": "orange", "label": CTX_LABELS["orange"],
                "messages": since["messages"], "chars": since["chars"],
                "text": "提示：距上次交接已有 %d 条 / %d 字，建议用 colon brief 写交接卡后新开会话。" %
                        (since["messages"], since["chars"])}
    out = {"agent": agent, "project": project, "cursor": last, "next_seq": next_seq,
           "count": len(items), "mode": effective, "unread_left": new_left,
           "in_hand": in_hand, "items": items, "context_hint": hint}
    if budget is not None:
        out["budget"] = budget
        out["chars_used"] = used
    return out


def _check_room_access(conn, row, project, agent, what="读取"):
    """房间硬边界：单条消息操作必须属于当前房间，Agent 还必须是该房间成员。"""
    if project is None:
        return
    pid = _pid(conn, project)
    if row["project_id"] != pid:
        raise RuleError("wrong_room", "消息 #%s 不在当前房间「%s」，不能%s" % (row["id"], project, what),
                        "先确认当前房间（colon whoami / colon use <key>），跨房间消息不可见也不可操作")
    if agent and agent != RESERVED_HUMAN and not _is_member(conn, pid, agent):
        raise RuleError("not_member", "%s 还没加入房间「%s」，不能%s消息" % (agent, project, what),
                        "先加入房间：colon join %s --project %s" % (agent, project))


def read(msg_id, project=None, agent=None):
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM messages WHERE id=?", (int(msg_id),)).fetchone()
        if not row:
            raise RuleError("not_found", "消息不存在：#%s" % msg_id)
        _check_room_access(conn, row, project, agent, "读取")
        if agent and agent != RESERVED_HUMAN:
            _active_or_raise(conn, row["project_id"])
        return _row_to_dict(row, full=True)
    finally:
        conn.close()


def pending(agent, project="default", limit=50):
    """在手：读到了但还没 ack 掉的消息（done < id <= seen）。"""
    conn = connect()
    try:
        pid = _pid(conn, project)
        _active_or_raise(conn, pid)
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
        _active_or_raise(conn, pid)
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


def claim(agent, msg_id, project=None):
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM messages WHERE id=?", (int(msg_id),)).fetchone()
        if not row:
            raise RuleError("not_found", "消息不存在：#%s" % msg_id)
        check_agent(conn, agent)
        _check_room_access(conn, row, project, agent, "认领")
        _active_or_raise(conn, row["project_id"])
        conn.execute("UPDATE messages SET claimed_by=?, claimed_at=? WHERE id=?", (agent, now_str(), int(msg_id)))
        conn.commit()
        return {"ok": True, "id": int(msg_id), "claimed_by": agent, "claimed_at": now_str()}
    finally:
        conn.close()


def resolve(msg_id, agent=None, project=None):
    conn = connect()
    try:
        row = conn.execute("SELECT * FROM messages WHERE id=?", (int(msg_id),)).fetchone()
        if not row:
            raise RuleError("not_found", "消息不存在：#%s" % msg_id)
        _check_room_access(conn, row, project, agent, "标记答复")
        _active_or_raise(conn, row["project_id"])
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



# ---------------------------------------------------------------- 机面通道 wire

def _wire_row(r, full=True):
    d = dict(r)
    try:
        d["to"] = json.loads(d.pop("to_json", "[]"))
    except Exception:
        d["to"] = []
    try:
        d["payload"] = json.loads(d["payload"]) if d.get("payload") else None
    except Exception:
        pass
    if not full:
        d.pop("payload", None)
    return d


def wire_post(sender, to, thread, op, ref=None, digest=None, note="", payload=None,
              project="default"):
    """Agent 之间的紧凑信号。thread 必填；op 受控词表；高保真内容落产物文件，这里只带指针+哈希+短备注。"""
    thread = (thread or "").strip()
    if not thread:
        raise RuleError("no_thread", "wire 必须带 thread（指明是哪件事）", "同一件事沿用同一个 thread")
    thread = _normalize_thread_ref(thread, project)
    op = (op or "").strip().lower()
    if op not in WIRE_OPS:
        raise RuleError("bad_op", "wire op 不在词表里：%s" % op, "可用：" + " / ".join(WIRE_OPS))
    payload_text = None
    if payload is not None:
        if isinstance(payload, str):
            payload_text = payload.strip() or None
        else:
            payload_text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        if payload_text and len(payload_text) > WIRE_MAX_PAYLOAD:
            payload_text = payload_text[: WIRE_MAX_PAYLOAD - 1] + "…"
    note = (note or "").strip()[:120] or None
    ref = (ref or "").strip()[:240] or None
    digest = (digest or "").strip()[:32] or None
    conn = connect()
    try:
        check_agent(conn, sender, "sender")
        pid = _pid(conn, project)
        _active_or_raise(conn, pid)
        if sender != RESERVED_HUMAN and not _is_member(conn, pid, sender):
            raise RuleError("not_member", "%s 还没加入房间「%s」，不能发言" % (sender, project),
                            "先加入房间：colon join %s --project %s" % (sender, project))
        to = _check_to(conn, to, pid)
        cur = conn.execute(
            "INSERT INTO wire(ts, project_id, sender, to_json, thread, op, ref, digest, note, payload) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (now_str(), pid, sender, json.dumps(to, ensure_ascii=False), thread, op, ref, digest, note, payload_text),
        )
        wid = cur.lastrowid
        conn.execute("UPDATE agents SET last_seen=? WHERE name=?", (now_str(), sender))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "id": wid, "ts": now_str(), "wire": True, "op": op, "thread": thread, "to": to}


def wire_pull(agent, project="default", thread=None, limit=50):
    """收机面信号（id > ack_seq，发给我的或 @all 的、别人发的）。pull 即推进机面游标。"""
    conn = connect()
    try:
        check_agent(conn, agent)
        pid = _pid(conn, project)
        _active_or_raise(conn, pid)
        row = conn.execute("SELECT * FROM wire_cursors WHERE agent=? AND project_id=?", (agent, pid)).fetchone()
        last = row["ack_seq"] if row else 0
        sql, pat = _addressed_sql(agent)
        if thread:
            rows = conn.execute(
                "SELECT * FROM wire WHERE project_id=? AND id>? AND sender!=? AND thread=? AND " + sql +
                " ORDER BY id ASC LIMIT ?", (pid, last, agent, thread, pat, int(limit))).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM wire WHERE project_id=? AND id>? AND sender!=? AND " + sql +
                " ORDER BY id ASC LIMIT ?", (pid, last, agent, pat, int(limit))).fetchall()
        next_seq = max([r["id"] for r in rows], default=last)
        if rows:
            conn.execute(
                "INSERT INTO wire_cursors(agent, project_id, ack_seq, updated) VALUES(?,?,?,?) "
                "ON CONFLICT(agent, project_id) DO UPDATE SET ack_seq=excluded.ack_seq, updated=excluded.updated",
                (agent, pid, next_seq, now_str()))
            conn.commit()
        left = conn.execute("SELECT COUNT(*) n FROM wire WHERE project_id=? AND id>? AND sender!=? AND " + sql,
                            (pid, next_seq, agent, pat)).fetchone()["n"]
    finally:
        conn.close()
    return {"agent": agent, "project": project, "cursor": last, "next_seq": next_seq,
            "count": len(rows), "left": left, "items": [_wire_row(r) for r in rows]}


def wire_list(project="default", thread=None, limit=50):
    conn = connect()
    try:
        pid = _pid(conn, project)
        if thread:
            rows = conn.execute("SELECT * FROM wire WHERE project_id=? AND thread=? ORDER BY id DESC LIMIT ?",
                                (pid, thread, int(limit))).fetchall()
        else:
            rows = conn.execute("SELECT * FROM wire WHERE project_id=? ORDER BY id DESC LIMIT ?",
                                (pid, int(limit))).fetchall()
        return [_wire_row(r) for r in rows]
    finally:
        conn.close()


# ---------------------------------------------------------------- 人面视图：任务看板

STATUS_LABEL = {"todo": "待接单", "doing": "进行中", "waiting": "待你拍板",
                "review": "待验收", "blocked": "卡住了", "done": "已完成"}


def _parse_ts(t):
    try:
        return datetime.strptime(t, "%Y-%m-%d %H:%M:%S")
    except Exception:
        return None


# ---------------------------------------------------------------- 任务元数据（$任务号 / 优先级 / 排序）

PRIORITIES = ("P0", "P1", "P2", "P3")
TASK_SORTS = ("latest", "priority", "manual")
_PRIORITY_ORDER = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
_TASK_TABLES_SQL = (
    """CREATE TABLE IF NOT EXISTS task_meta (
      project_id INTEGER NOT NULL, thread TEXT NOT NULL, task_id INTEGER NOT NULL,
      priority TEXT NOT NULL DEFAULT 'P2', rank INTEGER NOT NULL DEFAULT 0,
      updated_by TEXT, updated_at TEXT, version INTEGER NOT NULL DEFAULT 1,
      created_at TEXT NOT NULL, PRIMARY KEY (project_id, thread), UNIQUE (project_id, task_id))""",
    """CREATE TABLE IF NOT EXISTS task_meta_audit (
      id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, project_id INTEGER NOT NULL,
      task_id INTEGER, thread TEXT, field TEXT NOT NULL, old TEXT, new TEXT, actor TEXT)""",
)


def _norm_thread(thread):
    """thread 规范形：单行化、去首尾空白；空串视为 None。"""
    return " ".join((thread or "").split()) or None


def _ensure_task_tables(conn):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='task_meta'").fetchone():
        for sql in _TASK_TABLES_SQL:
            conn.execute(sql)
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='task_meta_audit'").fetchone():
        conn.execute(_TASK_TABLES_SQL[1])


_JUNK_THREAD_RE = re.compile(r"^\$?\d+$")


def _is_junk_thread(thread):
    """纯数字 / $12 形式的线程名：那是任务号或消息号，不是任务标题（#405 幽灵任务）。

    历史上 `task done $14` 别名没解析时，字面 `$14` 或消息号被当成 thread 建了任务，
    看板上就出现一堆「$14」「302」「307」这类数字标题的孪生/幽灵任务。
    这里统一判死：这种 thread 永远不分配任务号，已存在的连任务记录一起清掉；
    历史消息一条不删，只是不再当任务挂出来。
    """
    return bool(_JUNK_THREAD_RE.match((thread or "").strip()))


def _discover_threads(conn, pid):
    """本房间出现过的 thread，按首次出现顺序（消息优先，其次机面信号）。"""
    out = []
    for r in conn.execute(
            "SELECT thread, MIN(id) AS first FROM messages WHERE project_id=? AND thread IS NOT NULL "
            "AND trim(thread)!='' GROUP BY thread ORDER BY first", (pid,)).fetchall():
        if r["thread"] not in out and not _is_junk_thread(r["thread"]):
            out.append(r["thread"])
    for r in conn.execute(
            "SELECT thread, MIN(id) AS first FROM wire WHERE project_id=? AND thread IS NOT NULL "
            "AND trim(thread)!='' GROUP BY thread ORDER BY first", (pid,)).fetchall():
        if r["thread"] not in out and not _is_junk_thread(r["thread"]):
            out.append(r["thread"])
    return out


def _sync_task_meta(conn, pid):
    """幂等分配任务号：thread 首次出现时拿 $task_id（max+1，不复用），默认 P2、rank 步长 1000。"""
    _ensure_task_tables(conn)
    rows = {r["thread"]: dict(r) for r in conn.execute(
        "SELECT * FROM task_meta WHERE project_id=?", (pid,)).fetchall()}
    # 清掉历史上被当成任务建出来的数字标题任务（幽灵任务）：消息不删，只摘掉任务记录。
    for t in [t for t in rows if _is_junk_thread(t)]:
        conn.execute("DELETE FROM task_meta WHERE project_id=? AND thread=?", (pid, t))
        conn.execute("DELETE FROM task_closed WHERE project_id=? AND thread=?", (pid, t))
        rows.pop(t, None)
    nid = conn.execute("SELECT COALESCE(MAX(task_id),0)+1 FROM task_meta WHERE project_id=?",
                       (pid,)).fetchone()[0]
    nrank = conn.execute("SELECT COALESCE(MAX(rank),0)+1000 FROM task_meta WHERE project_id=?",
                         (pid,)).fetchone()[0]
    for t in _discover_threads(conn, pid):
        if t in rows:
            continue
        ts = now_str()
        conn.execute(
            "INSERT INTO task_meta(project_id,thread,task_id,priority,rank,version,created_at) "
            "VALUES(?,?,?,?,?,?,?)", (pid, t, nid, "P2", nrank, 1, ts))
        rows[t] = {"project_id": pid, "thread": t, "task_id": nid, "priority": "P2",
                   "rank": nrank, "updated_by": None, "updated_at": None, "version": 1,
                   "created_at": ts}
        nid += 1
        nrank += 1000
    return rows


def _resolve_task_ref(conn, pid, ref):
    """把 $12 或 thread 解析成 task_meta 行；未知/跨房间报错，绝不新建。"""
    ref = (ref or "").strip()
    if not ref:
        raise RuleError("task_not_found", "要给任务号或 thread",
                        "看板上任务显示为 $12 · 标题，直接传 $12 或 thread")
    if ref.startswith("$") or ref.isdigit():
        num = (ref[1:] if ref.startswith("$") else ref).strip()
        if not num.isdigit():
            raise RuleError("task_not_found", "任务号格式是 $12", "例如：task priority $12 P0")
        row = conn.execute("SELECT * FROM task_meta WHERE project_id=? AND task_id=?",
                           (pid, int(num))).fetchone()
        if not row:
            raise RuleError("task_not_found", "本房间没有任务 %s" % ref,
                            "先 colon task list 看当前任务号")
        return dict(row)
    row = conn.execute("SELECT * FROM task_meta WHERE project_id=? AND thread=?",
                       (pid, ref)).fetchone()
    if not row:
        raise RuleError("task_not_found", "本房间没有这个任务：%s" % ref,
                        "回复任务请用 $任务号 或看板复制的 thread，不要手写截断标题")
    return dict(row)


def set_task_meta(project="default", ref="", priority=None, rank=None,
                  expected_version=None, actor=None):
    """改任务优先级 / 手动排序值；带 expected_version 做乐观锁，变更只写审计不进消息时间线。"""
    conn = connect()
    try:
        pid = _pid(conn, project)
        _sync_task_meta(conn, pid)
        row = _resolve_task_ref(conn, pid, ref)
        changes = []
        if priority is not None:
            p = str(priority).strip().upper()
            if p not in PRIORITIES:
                raise RuleError("bad_priority", "优先级只能是 P0 / P1 / P2 / P3：%s" % priority,
                                "P0 最高，P3 最低；默认 P2")
            if p != row["priority"]:
                changes.append(("priority", row["priority"], p))
                row["priority"] = p
        if rank is not None:
            try:
                rk = int(rank)
            except (TypeError, ValueError):
                raise RuleError("bad_rank", "rank 必须是整数：%s" % rank, "手动排序值，步长 1000")
            if rk != row["rank"]:
                changes.append(("rank", str(row["rank"]), str(rk)))
                row["rank"] = rk
        if expected_version is not None:
            try:
                ev = int(expected_version)
            except (TypeError, ValueError):
                raise RuleError("conflict", "expected_version 必须是整数")
            if ev != int(row["version"]):
                raise RuleError("conflict", "任务 $%d 已被改动（当前 v%d，你带的是 v%s）" %
                                (row["task_id"], row["version"], expected_version),
                                "刷新看板拿到最新 version 再改")
        if changes:
            who = actor or RESERVED_HUMAN
            ts = now_str()
            conn.execute(
                "UPDATE task_meta SET priority=?, rank=?, updated_by=?, updated_at=?, "
                "version=version+1 WHERE project_id=? AND thread=?",
                (row["priority"], row["rank"], who, ts, pid, row["thread"]))
            for field, old, new in changes:
                conn.execute(
                    "INSERT INTO task_meta_audit(ts, project_id, task_id, thread, field, old, new, actor) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (ts, pid, row["task_id"], row["thread"], field, old, new, who))
            row["version"] += 1
            row["updated_by"] = who
            row["updated_at"] = ts
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "task": row, "changed": [c[0] for c in changes]}


def _ts_key(x):
    t = _parse_ts(x.get("latest_ts")) if x.get("latest_ts") else None
    return t.timestamp() if t else 0


def tasks(project="default", sort="latest"):
    """把消息和机面信号按「一件事」（thread）聚合成人能看懂的卡片。

    状态机（从证据推，不靠人手工维护）：
      blocked  —— 最新是一条未解除的 blocker（之后没人在这件事上说话）
      waiting  —— 有发给 @human 的未答复 ask（待你决策）
      done     —— 有未答复 ask 但最新 wire 是 done；或这件事只有协作、没有悬而未决的 ask
      doing    —— ask 已有人接单 / 收到 progress·sync·handoff 信号
      todo     —— 有未答复 ask，还没人接单
    """
    conn = connect()
    try:
        pid = _pid(conn, project)
        msgs = [_row_to_dict(r, full=True) for r in conn.execute(
            "SELECT * FROM messages WHERE project_id=? ORDER BY id ASC", (pid,)).fetchall()]
        wires = [_wire_row(r) for r in conn.execute(
            "SELECT * FROM wire WHERE project_id=? ORDER BY id ASC", (pid,)).fetchall()]
        closed = {r["thread"]: dict(r) for r in conn.execute(
            "SELECT thread, closed_by, closed_at FROM task_closed WHERE project_id=?", (pid,)).fetchall()}
        _sync_task_meta(conn, pid)
        meta = {r["thread"]: dict(r) for r in conn.execute(
            "SELECT thread, task_id, priority, rank, version, updated_by, updated_at "
            "FROM task_meta WHERE project_id=?", (pid,)).fetchall()}
        conn.commit()
    finally:
        conn.close()

    groups = {}
    order = []
    for m in msgs:
        t = m.get("thread")
        if not t:
            if m["kind"] not in ("ask", "handoff", "blocker"):
                continue
            t = (m.get("summary") or ("消息 #%d" % m["id"]))[:28]
        if _is_junk_thread(t):
            continue   # 「302」「$14」这类数字线程不是任务（#405 幽灵任务）
        if t not in groups:
            groups[t] = {"thread": t, "msgs": [], "wires": []}
            order.append(t)
        groups[t]["msgs"].append(m)
    for w in wires:
        if _is_junk_thread(w["thread"]):
            continue
        if w["thread"] not in groups:
            groups[w["thread"]] = {"thread": w["thread"], "msgs": [], "wires": []}
            order.append(w["thread"])
        groups[w["thread"]]["wires"].append(w)

    now = datetime.now()
    out = []
    stats = {"doing": 0, "waiting": 0, "review": 0, "blocked": 0, "done": 0, "todo": 0}
    for t in order:
        g = groups[t]
        ms, ws = g["msgs"], g["wires"]
        last_m = ms[-1] if ms else None
        last_w = ws[-1] if ws else None
        open_asks = [m for m in ms if m.get("needs_reply") and m.get("state") == "open"]
        last_blk = None
        for m in ms:
            if m["kind"] == "blocker":
                last_blk = m
        if last_blk and last_m and last_m["id"] == last_blk["id"]:
            blocked = last_blk
        else:
            blocked = None
        asks_to_human = [m for m in open_asks if RESERVED_HUMAN in (m.get("to") or [])]
        claimed = [m for m in open_asks if m.get("claimed_by")]

        if t in closed:
            status = "done"
        elif last_w and last_w["op"] == "done" and not asks_to_human:
            status = "review"   # 执行者已报完成，等派发人（人）确认结项
        elif asks_to_human:
            status = "waiting"
        elif blocked or (last_w and last_w["op"] == "block"):
            blocked = blocked or {"sender": last_w.get("sender")}
            status = "blocked"
        elif open_asks:
            status = "doing" if claimed else "todo"
        elif last_w and last_w["op"] in ("claim", "progress", "sync", "handoff", "reopen"):
            status = "doing"
        else:
            status = "review"

        # 负责人：有人接单看接单人；否则看最近一条消息/信号的对象
        owner = None
        if claimed:
            owner = claimed[-1].get("claimed_by")
        elif last_m:
            for x in (last_m.get("to") or []):
                if x not in (RESERVED_HUMAN, "@all"):
                    owner = x
                    break
        if not owner and last_w and last_w["sender"] != RESERVED_HUMAN:
            owner = last_w["sender"]
        if not owner and last_w:
            for x in (last_w.get("to") or []):
                if x not in (RESERVED_HUMAN, "@all"):
                    owner = x
                    break

        # 超时：未答复 ask 超过 ACK_GRACE_MIN 分钟还没接单
        overdue = False
        for m in open_asks:
            if m.get("claimed_by"):
                continue
            base = _parse_ts(m["ts"]) if m.get("ts") else None
            if base and (now - base).total_seconds() / 60 > ACK_GRACE_MIN:
                overdue = True

        # 最新动态（给人看的一句话）
        # 消息表与 wire 表的 id 各自编号，不能跨表比 id：按时间戳排，同一秒内消息优先、wire 在后更“新”
        cand = []
        if last_m:
            cand.append((last_m["ts"] or "", 0, "msg", last_m))
        if last_w:
            cand.append((last_w["ts"] or "", 1, "wire", last_w))
        cand.sort(key=lambda x: (x[0], x[1]))
        latest = cand[-1] if cand else None
        latest_text = ""
        latest_ts = ""
        if latest:
            tag_kind = latest[2]
            item = latest[3]
            latest_ts = item["ts"]
            if tag_kind == "msg":
                latest_text = "%s：%s" % (item["sender"], (item.get("summary") or "")[:60])
            else:
                op_cn = {"claim": "接单", "progress": "报进度", "done": "完成", "sync": "同步",
                         "handoff": "交接", "block": "报阻塞"}.get(item["op"], item["op"])
                latest_text = "%s %s%s" % (item["sender"], op_cn,
                                           (" · " + item["note"]) if item.get("note") else
                                           ((" · " + item["ref"]) if item.get("ref") else ""))

        # 下一步（给人看）
        if status == "waiting":
            nxt = "待你决策：" + " ".join("#%d" % m["id"] for m in asks_to_human)
            actions = ["task_done"]
        elif status == "todo":
            nxt = "等 %s 接单" % (owner or "对方")
            actions = ["nudge"]
        elif status == "blocked":
            nxt = "%s 反馈任务受阻，需你或相关成员协助处理" % (owner or blocked["sender"])
            actions = ["reply"]
        elif status == "doing":
            nxt = "%s 正在办" % (owner or "AI")
            actions = ["nudge", "task_done"]
        elif status == "review":
            nxt = "%s 已报完成，待你验收确认结项" % (owner or "执行者")
            actions = ["task_done"]
        else:
            nxt = "已完成"
            actions = []

        stats[status] += 1
        mt = meta.get(t) or {}
        out.append({
            "thread": t, "title": t,
            "task_id": mt.get("task_id"), "priority": mt.get("priority", "P2"),
            "rank": mt.get("rank", 0), "version": mt.get("version", 1),
            "updated_by": mt.get("updated_by"), "updated_at": mt.get("updated_at"),
            "status": status, "status_label": STATUS_LABEL[status],
            "owner": owner, "overdue": overdue,
            "ask_ids": [m["id"] for m in open_asks],
            "asks_to_human": [m["id"] for m in asks_to_human],
            "claimed_by": owner if claimed else None,
            "latest_ts": latest_ts, "latest_text": latest_text,
            "next": nxt, "actions": actions,
            "msg_count": len(ms), "wire_count": len(ws),
            "size": {"messages": len(ms), "chars": sum(len(m.get("body") or "") for m in ms)},
            "last_wire": ({"op": last_w["op"], "sender": last_w["sender"], "ts": last_w["ts"],
                           "ref": last_w.get("ref"), "digest": last_w.get("digest"),
                           "note": last_w.get("note")} if last_w else None),
            "last_handoff": ({"agent": last_h["sender"], "ts": last_h["ts"]}
                             if (last_h := next((w for w in reversed(ws) if w.get("op") == "handoff"), None)) else None),
            "sort_id": (ms[-1]["id"] * 2 if ms else 0) + (1 if last_w else 0) + (last_w["id"] if last_w else 0) * 0,
            "messages": ms, "wires": ws,
        })

    # 排序模式：latest 最新动态时间倒序（默认，保持原行为）；priority 按 P0→P3 再看最新；manual 按 rank 升序
    sort = sort if sort in TASK_SORTS else "latest"
    if sort == "priority":
        out.sort(key=lambda x: (_PRIORITY_ORDER.get(x.get("priority"), 9),
                                -_ts_key(x), -x.get("sort_id", 0)))
    elif sort == "manual":
        out.sort(key=lambda x: (x.get("rank") or 0, x.get("task_id") or 0))
    else:
        out.sort(key=lambda x: (-_ts_key(x), -x.get("sort_id", 0)))
    # 换班提醒：任务按「该线程自上次换班后新增」，房间按「自上次换班后新增」——点一次复制就归零
    conn = connect()
    try:
        for t in out:
            after, base_ts = _handoff_baseline(conn, pid, t["thread"])
            sh = _count_since(t["messages"], after, base_ts)
            t["since_handoff"] = sh
            lvl = "yellow" if (sh["messages"] > CTX_THREAD_MSGS or sh["chars"] > CTX_THREAD_CHARS) else "ok"
            t["context"] = {"level": lvl, "label": CTX_LABELS[lvl], "since_handoff": sh}
        since = _room_since_handoff(conn, pid)
    finally:
        conn.close()
    if since["messages"] > CTX_ROOM_MSGS or since["chars"] > CTX_ROOM_CHARS:
        room_lvl, room_label = "orange", CTX_LABELS["orange"]
    elif any(t["context"]["level"] == "yellow" for t in out):
        room_lvl, room_label = "yellow", "有任务单线程体量偏大，可准备交接"
    else:
        room_lvl, room_label = "ok", CTX_LABELS["ok"]
    ctx = {"mode": "volume_estimate", "note": CTX_NOTE,
           "thresholds": {"thread_msgs": CTX_THREAD_MSGS, "thread_chars": CTX_THREAD_CHARS,
                          "room_msgs": CTX_ROOM_MSGS, "room_chars": CTX_ROOM_CHARS},
           "since_handoff": since, "level": room_lvl, "label": room_label}
    return {"project": project, "sort": sort, "context": ctx, "generated_at": now_str(), "stats": stats,
            "total": len(out), "tasks": out, "status_label": STATUS_LABEL}


MAX_TITLE = 24


def dispatch_human(title, to, detail="", project="default", ref=None, actor=None):
    """派一件事（人面 / `colon task new`）：短标题（≤24 字）+ 选执行者 → 一条带 thread 的 ask。
    actor 缺省记人类；Agent 从 CLI `--as @xxx task new` 派单时记该 Agent，不冒名人类。"""
    title = (title or "").strip()
    if not title:
        raise RuleError("empty_title", "先写清楚要办什么事")
    flat = " ".join(title.split())
    if len(flat) > MAX_TITLE:
        raise RuleError("title_too_long",
                        "任务标题最多 %d 字，现在是 %d 字：%s" % (MAX_TITLE, len(flat), flat[:30] + "…"),
                        "标题只写一句话（≤%d 字，作为任务名和 $任务号显示名），长说明写进备注" % MAX_TITLE)
    # 派单是「人派给执行者」：收件人里的 @human 去掉，避免 self-ask 被当成要人拍板
    tos = [t.strip() for t in re.split(r"[,，\s]+", to) if t.strip()] if isinstance(to, str) else list(to or [])
    tos = [t for t in tos if t.strip() and t.strip() != RESERVED_HUMAN]
    if not tos:
        raise RuleError("no_to", "任务要有执行者", "选择至少一名成员，或写 @all 发给全员")
    thread = flat  # 标题已是短标题，不再截断；thread = 短标题
    body = (detail or "").strip() or title
    # 派单入口已自校验标题/执行者；沿用「派单不要求指针」口径，Agent 用 task new 也不会被指针规则拦下
    r = send(actor or RESERVED_HUMAN, tos, body, kind="ask", thread=thread, project=project,
             refs=[ref] if ref else None, summary=flat, force=True)
    r["thread"] = thread
    return r


def resolve_thread(thread, project="default", actor=None):
    """派发人/人确认结项：关闭未答复 ask，并记入 task_closed（执行者的 wire done 只进入待验收）。"""
    thread = _normalize_thread_ref(thread, project)
    if not thread:
        raise RuleError("no_thread", "必须提供 thread", "从看板选择要结项的任务")
    conn = connect()
    try:
        pid = _pid(conn, project)
        cur = conn.execute(
            "UPDATE messages SET state='answered' WHERE project_id=? AND thread=? AND needs_reply=1 AND state='open'",
            (pid, thread))
        n = cur.rowcount
        conn.execute(
            "INSERT INTO task_closed(project_id, thread, closed_by, closed_at) VALUES(?,?,?,?) "
            "ON CONFLICT(project_id, thread) DO UPDATE SET closed_by=excluded.closed_by, closed_at=excluded.closed_at",
            (pid, thread, actor or RESERVED_HUMAN, now_str()))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "thread": thread, "resolved": n, "closed": True}


def reopen_thread(thread, project="default", actor=None, note=None):
    """人手动重新唤起一件已验收/已结束的任务：移出结项表、发一条 @负责人 的说明，并把状态拉回进行中。"""
    thread = (thread or "").strip()
    if not thread:
        raise RuleError("no_thread", "必须提供 thread", "从看板已完成区选择要重新唤起的任务")
    thread = _normalize_thread_ref(thread, project)
    conn = connect()
    try:
        pid = _pid(conn, project)
        conn.execute("DELETE FROM task_closed WHERE project_id=? AND thread=?", (pid, thread))
        owner = None
        rows = conn.execute(
            "SELECT sender, to_json FROM messages WHERE project_id=? AND thread=? ORDER BY id DESC",
            (pid, thread)).fetchall()
        for r in rows:
            if r["sender"] != RESERVED_HUMAN:
                owner = r["sender"]; break
            try:
                tos = json.loads(r["to_json"] or "[]")
            except Exception:
                tos = []
            pick = [x for x in tos if x not in (RESERVED_HUMAN, "@all")]
            if pick:
                owner = pick[0]; break
        conn.commit()
    finally:
        conn.close()
    to = [owner] if owner else ["@all"]
    body = (note or "").strip() or "任务重新唤起：请继续跟进并同步最新进展。"
    sender = actor or RESERVED_HUMAN
    m = send(sender, to, body, kind="say", thread=thread, project=project, summary="重新唤起")
    wire_post(sender, to, thread, "reopen", note=body[:120], project=project)
    return {"ok": True, "thread": thread, "reopened": True, "to": to, "id": m.get("id")}


def board():
    """一屏看所有房间：每个 agent 的 未读(seen) / 在手(done) / 待答复 / 超时未接单 / 最后活动。"""
    conn = connect()
    try:
        projects = [dict(r) for r in conn.execute("SELECT * FROM projects ORDER BY id").fetchall()]
        agents = [dict(r) for r in conn.execute("SELECT * FROM agents ORDER BY kind DESC, name").fetchall()]
        out = []
        now = datetime.now()
        for p in projects:
            if p.get("archived_at"):
                continue  # 归档房间不计入活动统计 / 通知
            pid = p["id"]
            stat = []
            for a in agents:
                if a["name"] == RESERVED_HUMAN:
                    continue
                c = conn.execute("SELECT * FROM cursors WHERE agent=? AND project_id=?", (a["name"], pid)).fetchone()
                sql, pat = _addressed_sql(a["name"])
                if not c:
                    # 已登记但还没在本房间上过台的成员：给人看到它在，只是还没读
                    unseen = conn.execute("SELECT COUNT(*) n FROM messages WHERE project_id=? AND sender!=? AND " + sql,
                                          (pid, a["name"], pat)).fetchone()["n"]
                    stat.append({"agent": a["name"], "label": a["label"], "kind": a["kind"],
                                 "unclaimed_new": unseen, "in_hand": 0, "seen_seq": 0, "done_seq": 0})
                    continue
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


# ---------------------------------------------------------------- 大厅 · 总控

def room_info(project="default"):
    """一个房间的概况：基本信息 + 成员名单 + watcher 开关 + 任务统计。"""
    p = get_project(project)
    d = tasks(p["key"])
    return {"key": p["key"], "name": p["name"], "root": p.get("root"), "about": p.get("about"),
            "watcher": bool(p.get("watcher")), "created": p.get("created"),
            "archived": bool(p.get("archived_at")), "archived_at": p.get("archived_at"),
            "archived_by": p.get("archived_by"),
            "members": room_members(p["key"]), "stats": d["stats"], "task_count": len(d["tasks"])}


def hall():
    """大厅（总控台）：所有房间一屏总览——成员数、任务状态、watcher、最后活动。"""
    conn = connect()
    try:
        projects = [dict(r) for r in conn.execute("SELECT * FROM projects ORDER BY id").fetchall()]
        last = {r["project_id"]: dict(r) for r in conn.execute(
            "SELECT project_id, MAX(ts) t, COUNT(*) n FROM messages GROUP BY project_id").fetchall()}
        mcount = {r["project_id"]: r["n"] for r in conn.execute(
            "SELECT project_id, COUNT(*) n FROM room_members GROUP BY project_id").fetchall()}
    finally:
        conn.close()
    rooms = []
    for p in projects:
        d = tasks(p["key"])
        l = last.get(p["id"], {})
        rooms.append({
            "key": p["key"], "name": p["name"], "root": p.get("root"), "about": p.get("about"),
            "watcher": bool(p.get("watcher")), "created": p.get("created"),
            "archived": bool(p.get("archived_at")), "archived_at": p.get("archived_at"),
            "is_hall": p["key"] == "default",
            "members": mcount.get(p["id"], 0),
            "stats": d["stats"], "total": l.get("n", 0), "last_active": l.get("t"),
        })
    act = [r for r in rooms if not r["is_hall"] and not r.get("archived")]
    tot = {"rooms": len(act), "archived_rooms": len([r for r in rooms if r.get("archived")]),
           "members": sum(r["members"] for r in act),
           "waiting": sum(r["stats"].get("waiting", 0) for r in act),
           "review": sum(r["stats"].get("review", 0) for r in act),
           "blocked": sum(r["stats"].get("blocked", 0) for r in act),
           "doing": sum(r["stats"].get("doing", 0) for r in act),
           "todo": sum(r["stats"].get("todo", 0) for r in act),
           "done": sum(r["stats"].get("done", 0) for r in act)}
    return {"rooms": rooms, "totals": tot, "generated_at": now_str()}


# ---------------------------------------------------------------- 全局搜索（给人定位用）

def _like_escape(q):
    return q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _snippet(text, q, width=70):
    text = (text or "").replace("\n", " ").strip()
    if not text:
        return ""
    i = text.lower().find(q.lower())
    if i < 0:
        return text[:width]
    a = max(0, i - width // 2)
    b = min(len(text), a + width)
    return ("…" if a > 0 else "") + text[a:b] + ("…" if b < len(text) else "")


def search(q, project=None, limit=8):
    """跨房间搜索：房间 / 任务 / 消息 / 机面信号 / 成员。给人按关键词定位到「哪间房、哪件事、哪句话」。"""
    q = (q or "").strip()
    if not q:
        return {"q": "", "rooms": [], "tasks": [], "messages": [], "wire": [], "members": [], "total": 0}
    pat = "%" + _like_escape(q) + "%"
    esc = " ESCAPE '\\'"
    conn = connect()
    try:
        projs = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM projects ORDER BY id").fetchall()}
        pid_filter = None
        if project and project != "all":
            pid_filter = _pid(conn, project)
        room_rows = conn.execute(
            "SELECT * FROM projects WHERE (key LIKE ?{e} OR name LIKE ?{e} OR COALESCE(about,'') LIKE ?{e} OR COALESCE(root,'') LIKE ?{e}) ORDER BY id LIMIT ?".format(e=esc),
            (pat, pat, pat, pat, limit)).fetchall()
        rooms = []
        for r in room_rows:
            if pid_filter is not None and r["id"] != pid_filter and r["key"] != "default":
                continue
            r = dict(r)
            rooms.append({"key": r["key"], "name": r["name"], "about": r.get("about"), "watcher": bool(r.get("watcher"))})

        sql = "SELECT m.*, p.key pkey, p.name pname FROM messages m JOIN projects p ON p.id=m.project_id WHERE (m.body LIKE ?{e} OR COALESCE(m.summary,'') LIKE ?{e} OR COALESCE(m.thread,'') LIKE ?{e} OR m.sender LIKE ?{e} OR COALESCE(m.refs,'') LIKE ?{e})".format(e=esc)
        args = [pat, pat, pat, pat, pat]
        if pid_filter is not None:
            sql += " AND m.project_id=?"; args.append(pid_filter)
        sql += " ORDER BY m.id DESC LIMIT ?"; args.append(limit)
        messages = []
        for r in conn.execute(sql, args).fetchall():
            d = _row_to_dict(r, full=True)
            messages.append({"id": d["id"], "ts": d["ts"], "project": r["pkey"], "project_name": r["pname"],
                             "sender": d["sender"], "to": d["to"], "kind": d["kind"], "thread": d.get("thread"),
                             "snippet": _snippet(d.get("body"), q)})

        sql = "SELECT w.*, p.key pkey, p.name pname FROM wire w JOIN projects p ON p.id=w.project_id WHERE (w.thread LIKE ?{e} OR COALESCE(w.note,'') LIKE ?{e} OR COALESCE(w.ref,'') LIKE ?{e} OR COALESCE(w.payload,'') LIKE ?{e} OR w.sender LIKE ?{e})".format(e=esc)
        args = [pat, pat, pat, pat, pat]
        if pid_filter is not None:
            sql += " AND w.project_id=?"; args.append(pid_filter)
        sql += " ORDER BY w.id DESC LIMIT ?"; args.append(limit)
        wires = []
        for r in conn.execute(sql, args).fetchall():
            d = _wire_row(r)
            wires.append({"id": d["id"], "ts": d["ts"], "project": r["pkey"], "project_name": r["pname"],
                          "sender": d["sender"], "to": d["to"], "thread": d["thread"], "op": d["op"],
                          "ref": d.get("ref"), "digest": d.get("digest"), "note": d.get("note"),
                          "payload": d.get("payload")})

        # 任务卡：按 thread / 标题 / 负责人 / 最新动态命中
        tasks_hit = []
        targets = [projs[pid_filter]] if pid_filter is not None else list(projs.values())
        ql = q.lower()
        for p in targets:
            for t in tasks(p["key"])["tasks"]:
                hay = " ".join([t.get("title") or "", t.get("thread") or "", t.get("owner") or "",
                                t.get("latest_text") or "", t.get("next") or ""]).lower()
                if ql in hay:
                    tasks_hit.append({"project": p["key"], "project_name": p["name"], "thread": t["thread"],
                                      "title": t["title"], "status": t["status"], "owner": t["owner"],
                                      "next": t["next"], "latest_ts": t["latest_ts"]})
                    if len(tasks_hit) >= limit:
                        break
            if len(tasks_hit) >= limit:
                break

        # 成员（按房间成员搜名字/身份）
        mem_sql = "SELECT m.agent, m.role, p.key pkey, p.name pname FROM room_members m JOIN projects p ON p.id=m.project_id WHERE (m.agent LIKE ?{e} OR COALESCE(m.role,'') LIKE ?{e})".format(e=esc)
        args = [pat, pat]
        if pid_filter is not None:
            mem_sql += " AND m.project_id=?"; args.append(pid_filter)
        mem_sql += " ORDER BY p.id, m.agent LIMIT ?"; args.append(limit)
        members = [{"agent": r["agent"], "role": r["role"], "project": r["pkey"], "project_name": r["pname"]}
                   for r in conn.execute(mem_sql, args).fetchall()]
    finally:
        conn.close()
    total = len(rooms) + len(tasks_hit) + len(messages) + len(wires) + len(members)
    return {"q": q, "rooms": rooms, "tasks": tasks_hit, "messages": messages, "wire": wires,
            "members": members, "total": total}
