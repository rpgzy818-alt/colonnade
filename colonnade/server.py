#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Colonnade 回廊 · 本地 HTTP 服务（:8787）

只监听 127.0.0.1，不对外暴露。页面每次现读 webui.html，改 UI 不用重启。
"""

import json
import os
import random
import shutil
import signal
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import __version__, core, shortcut

BASE = Path(__file__).resolve().parent
UPLOAD_DIR = core.HOME / "uploads"
MAX_UPLOAD = 20 * 1024 * 1024

PORT = int(os.environ.get("COLON_PORT") or core.saved_port() or "8787")
NOTIFY_INTERVAL = int(os.environ.get("COLON_TICK", "30"))
NOTIFY_ON = os.environ.get("COLON_NOTIFY", "1") == "1"

_last_notified = 0


def _notify_cfg():
    """读通知设置：mode（all/mention/off）、静音起止 HH:MM（都空=不静音）。读不到就当全开。"""
    try:
        s = core.get_settings()
        return s.get("notify_mode", "all"), s.get("quiet_start") or "", s.get("quiet_end") or ""
    except Exception:
        return "all", "", ""


def _in_quiet(qs, qe):
    if not qs or not qe:
        return False
    now = time.strftime("%H:%M")
    if qs <= qe:                      # 同一天内，如 13:00–14:00
        return qs <= now < qe
    return now >= qs or now < qe      # 跨零点，如 22:30–08:00


def notify(title, text):
    if not NOTIFY_ON:
        return
    mode, qs, qe = _notify_cfg()
    if mode == "off" or _in_quiet(qs, qe):
        return
    try:
        if os.name == "nt":
            return
        subprocess.run(["osascript", "-e",
                        'display notification "%s" with title "%s" sound name "Glass"' % (text, title)],
                       capture_output=True, timeout=5)
    except Exception:
        pass


def _max_msg_id():
    conn = core.connect()
    try:
        row = conn.execute("SELECT MAX(id) m FROM messages").fetchone()
        return row["m"] or 0
    finally:
        conn.close()


def watcher():
    global _last_notified
    while True:
        try:
            mode, qs, qe = _notify_cfg()
            if mode == "off" or _in_quiet(qs, qe):
                # 关闭或静音时段：不弹通知，游标追到最新，恢复后不补弹历史消息
                _last_notified = max(_last_notified, _max_msg_id())
            elif mode == "mention":
                # 只提醒 @human / @all 的新消息（自己发的不算）
                conn = core.connect()
                try:
                    rows = conn.execute(
                        "SELECT id, sender FROM messages WHERE id > ? AND sender != ? "
                        "AND (to_json LIKE ? OR to_json LIKE ?) ORDER BY id ASC",
                        (_last_notified, core.RESERVED_HUMAN, '%"@human"%', '%"@all"%')).fetchall()
                finally:
                    conn.close()
                if rows:
                    names = sorted(set(r["sender"] for r in rows))
                    notify("回廊 Colonnade", "%d 条 @你 的新消息（%s）" % (len(rows), "、".join(names)))
                _last_notified = max(_last_notified, _max_msg_id())
            else:
                b = core.board()
                names, total_new = [], 0
                for p in b["projects"]:
                    for a in p["agents"]:
                        if a["kind"] == "agent" and a["unclaimed_new"]:
                            total_new += a["unclaimed_new"]
                            names.append(a["label"])
                newest = _max_msg_id()
                if total_new and newest > _last_notified:
                    notify("回廊 Colonnade", "%d 条未读（%s）" % (total_new, "、".join(sorted(set(names)))))
                    _last_notified = newest
        except Exception:
            pass
        time.sleep(NOTIFY_INTERVAL)


def ingest_ref(r):
    if isinstance(r, dict) and r.get("type") == "file":
        # 文件只记指针不传内容：勾选即「挂路径」，Agent 拿到路径自己读
        name = str(r.get("name") or "").strip()[:120]
        path = str(r.get("path") or "").strip()[:400]
        if not name and not path:
            return None
        return {"type": "file", "name": name, "path": path}
    if not isinstance(r, str) or not r.strip():
        return None
    r = r.strip()
    if r.startswith("/uploads/"):
        return r if (UPLOAD_DIR / r[len("/uploads/"):]).exists() else None
    f = Path(r).expanduser()
    if f.is_file() and f.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        ext = ".jpg" if f.suffix.lower() == ".jpeg" else f.suffix.lower()
        name = time.strftime("%Y%m%d-%H%M%S-") + ("%04x" % random.randint(0, 0xFFFF)) + ext
        shutil.copy2(f, UPLOAD_DIR / name)
        return "/uploads/" + name
    return None


class Handler(BaseHTTPRequestHandler):
    server_version = "Colonnade/" + __version__

    def log_message(self, fmt, *args):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _html(self, text):
        body = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return {}

    def _err(self, e):
        if isinstance(e, core.RuleError):
            return self._json(e.as_dict(), 422)
        return self._json({"error": str(e)}, 400)

    def _upload(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0 or n > MAX_UPLOAD:
            return self._json({"error": "文件为空或超过 20MB"}, 413)
        raw = self.rfile.read(n)
        if raw[:4] == b"\x89PNG":
            ext = "png"
        elif raw[:3] == b"\xff\xd8\xff":
            ext = "jpg"
        elif raw[:4] == b"GIF8":
            ext = "gif"
        elif raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
            ext = "webp"
        else:
            return self._json({"error": "只接受 png / jpg / gif / webp"}, 415)
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        name = time.strftime("%Y%m%d-%H%M%S-") + ("%04x" % random.randint(0, 0xFFFF)) + "." + ext
        (UPLOAD_DIR / name).write_bytes(raw)
        return self._json({"ok": True, "url": "/uploads/" + name, "size": n})

    def _serve_site_asset(self, name):
        """只读提供官网同款静态图（如联系我们二维码），供本地界面离线可用。"""
        f = BASE.parent / "site" / "assets" / name
        if not f.exists():
            return self._json({"error": "not found"}, 404)
        data = f.read_bytes()
        ctype = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif",
                 "webp": "image/webp", "svg": "image/svg+xml"}.get(f.suffix[1:].lower(),
                                                                  "application/octet-stream")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "max-age=86400")
        self.end_headers()
        self.wfile.write(data)

    def _serve_upload(self, path):
        name = path[len("/uploads/"):]
        if not name or "/" in name or ".." in name or not name.replace(".", "").replace("-", "").replace("_", "").isalnum():
            return self._json({"error": "非法文件名"}, 400)
        f = UPLOAD_DIR / name
        if not f.exists():
            return self._json({"error": "not found"}, 404)
        data = f.read_bytes()
        ctype = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif",
                 "webp": "image/webp"}.get(f.suffix[1:].lower(), "application/octet-stream")
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "max-age=86400")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/":
                return self._html((BASE / "webui.html").read_text(encoding="utf-8"))
            if u.path == "/api/health":
                return self._json({"ok": True, "name": "colonnade", "version": __version__,
                                   "ts": core.now_str(), "db": str(core.DB_PATH),
                                   "repo": str(BASE.parent)})
            if u.path == "/api/board":
                return self._json(core.board())
            if u.path == "/api/tasks":
                return self._json(core.tasks(q.get("project") or "default",
                                             sort=q.get("sort") or "latest"))
            if u.path == "/api/task/resume":
                return self._json(core.resume_text(
                    project=q.get("project") or "default", ref=q.get("ref") or q.get("thread") or "",
                    card=q.get("card") or None))
            if u.path == "/api/wire":
                return self._json({"items": core.wire_list(q.get("project") or "default",
                                                           thread=q.get("thread"),
                                                           limit=int(q.get("limit", 50)))})
            if u.path == "/api/wire/pull":
                return self._json(core.wire_pull(q.get("agent") or "", q.get("project") or "default",
                                                 thread=q.get("thread"), limit=int(q.get("limit", 50))))
            if u.path == "/api/projects":
                return self._json({"items": core.list_projects()})
            if u.path == "/api/agents":
                return self._json({"items": core.list_agents()})
            if u.path == "/api/settings":
                return self._json(core.get_settings())
            if u.path == "/api/shortcut":
                return self._json({"ok": True, "path": str(shortcut.shortcut_path()),
                                   "exists": shortcut.shortcut_exists()})
            if u.path == "/api/poll":
                return self._json(core.poll(q.get("agent") or "", q.get("project") or "default",
                                            limit=int(q.get("limit", 20)), mode=q.get("mode", "index"),
                                            budget=int(q["budget"]) if q.get("budget") else None))
            if u.path == "/api/peek":
                return self._json(core.peek(q.get("agent") or "", q.get("project") or "default"))
            if u.path == "/api/pending":
                return self._json(core.pending(q.get("agent") or "", q.get("project") or "default",
                                               limit=int(q.get("limit", 50))))
            if u.path == "/api/message":
                return self._json(core.read(int(q.get("id", 0)), project=q.get("project") or "default",
                                            agent=q.get("agent") or None))
            if u.path == "/api/messages":
                proj = q.get("project") or "default"
                items = core.messages(limit=int(q.get("limit", 50)), since=int(q.get("since", 0)),
                                      before=int(q.get("before", 0)), project=proj)
                conn = core.connect()
                try:
                    pid = core._pid(conn, proj)
                    total = conn.execute("SELECT COUNT(*) n FROM messages WHERE project_id=?", (pid,)).fetchone()["n"]
                    older = bool(items) and bool(conn.execute(
                        "SELECT 1 FROM messages WHERE project_id=? AND id < ? LIMIT 1", (pid, items[-1]["id"])).fetchone())
                finally:
                    conn.close()
                return self._json({"items": items, "total": total, "has_more": older})
            if u.path == "/api/search":
                return self._json(core.search(q.get("q") or "", project=q.get("project") or None,
                                              limit=int(q.get("limit", 8))))
            if u.path == "/api/hall":
                return self._json(core.hall())
            if u.path == "/api/room":
                return self._json(core.room_info(q.get("key") or "default"))
            if u.path == "/api/room/export":
                return self._json(core.export_room_md(q.get("key") or q.get("project") or "default"))
            if u.path == "/assets/contact-qr.png":
                return self._serve_site_asset("contact-qr.png")
            if u.path.startswith("/uploads/"):
                return self._serve_upload(u.path)
            return self._json({"error": "not found", "path": u.path}, 404)
        except Exception as e:
            return self._err(e)

    def do_POST(self):
        u = urlparse(self.path)
        if u.path == "/api/upload":
            return self._upload()
        b = self._body()
        try:
            if u.path == "/api/settings":
                return self._json(core.update_settings(b))
            if u.path == "/api/shortcut":
                url = "http://127.0.0.1:%d/" % PORT
                proj = (b.get("project") or "").strip()
                if proj and "/" not in proj and "?" not in proj and "&" not in proj:
                    url += "?project=" + proj
                return self._json(shortcut.install(url))
            if u.path == "/api/send":
                refs = [x for x in (ingest_ref(r) for r in (b.get("refs") or [])) if x]
                send_to = b.get("to")
                if send_to is None:
                    send_to = ["@all"]
                return self._json(core.send(
                    sender=b.get("sender") or "", to=send_to,
                    kind=b.get("kind", "say"), thread=b.get("thread"), body=b.get("body", ""),
                    project=b.get("project") or "default", refs=refs or None,
                    needs_reply=b.get("needs_reply"), summary=b.get("summary"),
                    force=bool(b.get("force")),
                ))
            if u.path == "/api/ack":
                return self._json(core.ack(b.get("agent") or "", b.get("upto"), b.get("project") or "default",
                                           proof=b.get("proof"), force=bool(b.get("force"))))
            if u.path == "/api/claim":
                return self._json(core.claim(b.get("agent") or "", int(b.get("id", 0)),
                                                project=b.get("project") or "default"))
            if u.path == "/api/resolve":
                return self._json(core.resolve(int(b.get("id", 0)), agent=b.get("agent") or None,
                                                  project=b.get("project") or "default"))
            if u.path == "/api/seen":
                return self._json(core.mark_seen(b.get("agent") or core.RESERVED_HUMAN,
                                                 b.get("project") or "default", b.get("upto")))
            if u.path == "/api/projects":
                return self._json(core.add_project(b.get("key") or "", b.get("name"), b.get("root")))
            if u.path == "/api/join":
                return self._json(core.join(b.get("name") or "", b.get("kind") or "agent", b.get("label"),
                                            project=b.get("project"), role=b.get("role")))
            if u.path == "/api/room/update":
                return self._json(core.update_project(
                    b.get("key") or "", name=b.get("name"), new_key=b.get("new_key"), root=b.get("root"),
                    about=b.get("about"), watcher=b.get("watcher")))
            if u.path == "/api/room/archive":
                return self._json(core.archive_project(
                    b.get("key") or "", actor=b.get("actor") or core.RESERVED_HUMAN))
            if u.path == "/api/room/reopen":
                return self._json(core.restore_project(
                    b.get("key") or "", actor=b.get("actor") or core.RESERVED_HUMAN))
            if u.path == "/api/room/delete":
                return self._json(core.delete_project(
                    b.get("key") or "", confirm=b.get("confirm") is True))
            if u.path == "/api/member/role":
                return self._json(core.set_role(b.get("project") or "default", b.get("agent") or "",
                                                b.get("role") or ""))
            if u.path == "/api/member/remove":
                return self._json(core.remove_member(b.get("project") or "default", b.get("agent") or ""))
            if u.path == "/api/task/new":
                return self._json(core.dispatch_human(
                    b.get("title") or "", b.get("to") or "", detail=b.get("detail") or "",
                    project=b.get("project") or "default", ref=b.get("ref"),
                    actor=b.get("actor") or core.RESERVED_HUMAN))
            if u.path == "/api/task/brief":
                return self._json(core.generate_brief(
                    project=b.get("project") or "default", ref=b.get("ref") or b.get("thread") or "",
                    out=b.get("out") or None))
            if u.path == "/api/task/handoff":
                return self._json(core.task_handoff(
                    project=b.get("project") or "default", ref=b.get("ref") or b.get("thread") or ""))
            if u.path == "/api/task/take":
                return self._json(core.take_task(
                    project=b.get("project") or "default", ref=b.get("ref") or b.get("thread") or "",
                    agent=b.get("agent") or ""))
            if u.path == "/api/task/meta":
                return self._json(core.set_task_meta(
                    project=b.get("project") or "default", ref=b.get("ref") or "",
                    priority=b.get("priority"), rank=b.get("rank"),
                    expected_version=b.get("expected_version"),
                    actor=b.get("actor") or core.RESERVED_HUMAN))
            if u.path == "/api/task/done":
                return self._json(core.resolve_thread(b.get("thread") or "", b.get("project") or "default",
                                                     actor=b.get("actor") or core.RESERVED_HUMAN))
            if u.path == "/api/task/reopen":
                return self._json(core.reopen_thread(b.get("thread") or "", b.get("project") or "default",
                                                    actor=b.get("actor") or core.RESERVED_HUMAN,
                                                    note=b.get("note")))
            if u.path == "/api/task/nudge":
                r = core.send(b.get("actor") or core.RESERVED_HUMAN, b.get("to") or "@all",
                              b.get("text") or "请同步一下这件事的进度（一句话 + 指针即可）。",
                              kind="say", thread=b.get("thread"), project=b.get("project") or "default",
                              summary="催进度")
                return self._json(r)
            if u.path == "/api/wire":
                return self._json(core.wire_post(
                    b.get("sender") or "", b.get("to") or ["@all"], b.get("thread") or "",
                    b.get("op") or "", ref=b.get("ref"), digest=b.get("digest"),
                    note=b.get("note") or "", payload=b.get("payload"),
                    project=b.get("project") or "default"))
            return self._json({"error": "not found", "path": u.path}, 404)
        except Exception as e:
            return self._err(e)


def serve(port=None, notify_on=None):
    global PORT, NOTIFY_ON
    if port:
        PORT = int(port)
    if notify_on is not None:
        NOTIFY_ON = notify_on
    core.init_db()
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    # 有的宿主环境会把子进程的 SIGTERM 置为忽略；显式接管，保证 colon down 能停
    def _stop(*_a):
        os._exit(0)
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _stop)
        except Exception:
            pass
    threading.Thread(target=watcher, daemon=True).start()
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError as e:
        print("端口 %d 不可用：%s" % (PORT, e))
        raise SystemExit(1)
    print("回廊 Colonnade 已启动  http://127.0.0.1:%d  DB=%s" % (PORT, core.DB_PATH), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    serve()