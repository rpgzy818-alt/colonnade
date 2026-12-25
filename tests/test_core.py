#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""核心逻辑单元测试：python3 -m unittest discover -s tests -v"""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_TMP = tempfile.mkdtemp(prefix="colonnade-test-")
os.environ["COLON_DB"] = str(Path(_TMP) / "test.db")

from colonnade import core  # noqa: E402


class ColonnadeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        core.init_db()
        for n in ("@alice", "@bob", "@carol"):
            core.join(n)

    def setUp(self):
        conn = core.connect()
        conn.execute("DELETE FROM messages")
        conn.execute("DELETE FROM cursors")
        try:
            conn.execute("DELETE FROM wire")
            conn.execute("DELETE FROM wire_cursors")
        except Exception:
            pass
        for tbl in ("task_meta", "task_meta_audit", "settings"):
            try:
                conn.execute("DELETE FROM " + tbl)
            except Exception:
                pass
        conn.execute("DELETE FROM projects WHERE key != 'default'")
        conn.execute("DELETE FROM room_members")
        conn.commit()
        conn.close()
        core.add_project("p1", "项目一")
        core.add_project("p2", "项目二")
        for n in ("@alice", "@bob", "@carol"):
            core.join(n, project="p1")
            core.join(n, project="p2")

    # ---------- 身份 / 项目 ----------
    def test_join_and_reserved_human(self):
        r = core.join("@dave")
        self.assertTrue(r["ok"])
        with self.assertRaises(core.RuleError):
            core.join("@human", kind="agent")
        with self.assertRaises(core.RuleError):
            core.join("没有@符号")

    def test_unregistered_sender_blocked(self):
        with self.assertRaises(core.RuleError):
            core.send("@ghost", "@bob", "hi", project="p1")

    def test_project_isolation(self):
        core.send("@alice", "@bob", "p1 的消息", project="p1")
        core.send("@alice", "@bob", "p2 的消息", project="p2")
        d1 = core.poll("@bob", "p1")
        self.assertEqual([m["summary"] for m in d1["items"]], ["p1 的消息"])
        d2 = core.poll("@bob", "p2")
        self.assertEqual([m["summary"] for m in d2["items"]], ["p2 的消息"])
        # p1 的未读不会因为读了 p2 而变化
        self.assertEqual(core.peek("@bob", "p1")["new"], 0)
        self.assertEqual(core.peek("@bob", "p2")["new"], 0)

    # ---------- 公共信息 ----------
    def test_public_message_not_addressed(self):
        # 人面输入不 @ 任何人时，to 为空：写入房间记录，但不计为任何 Agent 的未读，也不触发 @all
        r = core.send("@human", [], "房间公告：下午一起评审", project="p1")
        self.assertTrue(r["ok"])
        self.assertEqual(r["to"], [])
        for who in ("@alice", "@bob", "@carol"):
            self.assertEqual(core.peek(who, "p1")["new"], 0)
            self.assertEqual(core.poll(who, "p1")["count"], 0)
        msgs = core.messages(project="p1")
        self.assertIn(r["id"], [m["id"] for m in msgs])
        self.assertEqual(core.read(r["id"], project="p1")["to"], [])
        # 显式 @all 才发给所有成员
        r2 = core.send("@human", ["@all"], "全员通知", project="p1")
        self.assertEqual(r2["to"], ["@all"])
        self.assertEqual(core.peek("@alice", "p1")["new"], 1)
        self.assertEqual(core.peek("@bob", "p1")["new"], 1)

    def test_public_message_does_not_wake_watcher_match(self):
        r = core.send("@human", [], "只是记录一下", project="p1")
        # 机器面/Agent 未读只看发给自己的或 @all，公共信息不出现
        self.assertNotIn(r["id"], [m["id"] for m in core.poll("@alice", "p1")["items"]])
        self.assertEqual(core.board()["projects"][0]["open_asks"], [])

    def test_task_dispatch_requires_target(self):
        with self.assertRaises(core.RuleError) as ctx:
            core.dispatch_human("没有执行者的任务", [], project="p1")
        self.assertEqual(ctx.exception.code, "no_to")

    # ---------- 规矩 ----------
    def test_rule_too_long(self):
        with self.assertRaises(core.RuleError) as ctx:
            core.send("@alice", "@bob", "长" * (core.MAX_BODY + 1), project="p1")
        self.assertEqual(ctx.exception.code, "too_long")
        r = core.send("@alice", "@bob", "长" * (core.MAX_BODY + 1), project="p1", force=True)
        self.assertTrue(r["ok"])
        self.assertTrue(core.read(r["id"])["meta"].get("forced"))

    def test_rule_thread_and_pointer(self):
        with self.assertRaises(core.RuleError) as c1:
            core.send("@alice", "@bob", "看 方案.md:10", kind="ask", project="p1")
        self.assertEqual(c1.exception.code, "no_thread")
        with self.assertRaises(core.RuleError) as c2:
            core.send("@alice", "@bob", "你看一下那个", kind="ask", thread="t", project="p1")
        self.assertEqual(c2.exception.code, "no_pointer")
        r = core.send("@alice", "@bob", "看 §5.6，请同步", kind="ask", thread="t", project="p1")
        self.assertTrue(r["ok"])
        m = core.read(r["id"])
        self.assertEqual(m["pointer"] if "pointer" in m else core.find_pointer(m["body"]), "§5.6")

    # ---------- 双游标 ----------
    def test_dual_cursor(self):
        for i in range(3):
            core.send("@alice", "@bob", "第%d条" % i, project="p1")
        polled = core.poll("@bob", "p1")
        self.assertEqual(polled["count"], 3)
        self.assertEqual(polled["in_hand"], 3)
        self.assertEqual(core.peek("@bob", "p1")["new"], 0)       # 读过了
        self.assertEqual(core.peek("@bob", "p1")["pending"], 3)   # 但还没干
        pend = core.pending("@bob", "p1")
        self.assertEqual(pend["count"], 3)
        r = core.ack("@bob", polled["next_seq"], "p1")
        self.assertEqual(r["cursor"], polled["next_seq"])
        self.assertEqual(r["in_hand_left"], 0)

    def test_ack_clamped_to_offered(self):
        for i in range(5):
            core.send("@alice", "@bob", "第%d条" % i, project="p1")
        core.poll("@bob", "p1", limit=2)          # 只投递到第 2 条
        last_id = core.messages(limit=1, project="p1")[0]["id"]
        r = core.ack("@bob", last_id, "p1")
        self.assertTrue(r["clamped"])
        self.assertLess(r["cursor"], last_id)
        # 剩余未读还能读到，不会丢
        again = core.poll("@bob", "p1")
        self.assertEqual(again["count"], 3)

    def test_ack_without_poll_does_nothing(self):
        core.send("@alice", "@bob", "hi", project="p1")
        r = core.ack("@bob", 999, "p1")
        self.assertEqual(r["cursor"], 0)

    # ---------- 凭据 ----------
    def test_proof_must_be_newer(self):
        core.send("@alice", "@bob", "改一下", project="p1")
        nxt = core.poll("@bob", "p1")["next_seq"]
        old = Path(_TMP) / "old.md"
        old.write_text("x")
        os.utime(old, (time.time() - 3600, time.time() - 3600))
        with self.assertRaises(core.RuleError) as ctx:
            core.ack("@bob", nxt, "p1", proof=str(old))
        self.assertEqual(ctx.exception.code, "stale_proof")
        new = Path(_TMP) / "new.md"
        new.write_text("y")
        r = core.ack("@bob", nxt, "p1", proof=str(new) + ":1")
        self.assertTrue(r["verified"])

    def test_proof_force(self):
        core.send("@alice", "@bob", "改一下", project="p1")
        nxt = core.poll("@bob", "p1")["next_seq"]
        old = Path(_TMP) / "old2.md"
        old.write_text("x")
        os.utime(old, (time.time() - 3600, time.time() - 3600))
        r = core.ack("@bob", nxt, "p1", proof=str(old), force=True)
        self.assertEqual(r["cursor"], nxt)

    # ---------- 上下文减重 ----------
    def test_index_mode_and_budget(self):
        long_body = "第一行摘要\n" + "细节" * 200
        core.send("@alice", "@bob", long_body, project="p1", force=True)
        idx = core.poll("@bob", "p1")
        self.assertEqual(idx["mode"], "index")
        self.assertNotIn("body", idx["items"][0])
        self.assertEqual(idx["items"][0]["summary"], "第一行摘要")
        self.assertGreater(idx["items"][0]["chars"], 400)
        core.send("@alice", "@bob", "第二条" + "细节" * 100, project="p1", force=True)
        core.poll("@bob", "p1", limit=10)  # drain
        core.send("@alice", "@bob", "第三条" + "细节" * 100, project="p1", force=True)
        full = core.poll("@bob", "p1", mode="full", budget=10)
        self.assertEqual(full["mode"], "index")
        core.send("@alice", "@bob", "第一行摘要\n" + "细节" * 100, project="p1", force=True)
        full2 = core.poll("@bob", "p1", mode="full", budget=100000)
        self.assertEqual(full2["mode"], "full")
        self.assertEqual(full2["items"][0]["summary"], "第一行摘要")

    # ---------- 接单 / 看板 ----------
    def test_claim_and_board(self):
        r = core.send("@alice", "@bob", "看 方案.md:10 请回", kind="ask", thread="t1", project="p1")
        core.poll("@bob", "p1")
        core.claim("@bob", r["id"], project="p1")
        b = core.board()
        p1 = [p for p in b["projects"] if p["key"] == "p1"][0]
        self.assertEqual(len(p1["open_asks"]), 1)
        self.assertEqual(p1["open_asks"][0]["claimed_by"], "@bob")
        core.resolve(r["id"], project="p1")
        b2 = core.board()
        p1b = [p for p in b2["projects"] if p["key"] == "p1"][0]
        self.assertEqual(len(p1b["open_asks"]), 0)

    # ---------- 机面通道 wire ----------
    def test_wire_post_pull(self):
        r = core.wire_post("@alice", "@bob", "首页改版", "progress", ref="site/index.html:10",
                           digest="abc12345", payload={"pct": 60}, project="p1")
        self.assertTrue(r["ok"])
        d = core.wire_pull("@bob", "p1")
        self.assertEqual(d["count"], 1)
        self.assertEqual(d["items"][0]["op"], "progress")
        self.assertEqual(d["items"][0]["payload"]["pct"], 60)
        self.assertEqual(d["left"], 0)
        self.assertEqual(core.wire_pull("@bob", "p1")["count"], 0)
        # 不是发给 carol 的，carol 收不到
        self.assertEqual(core.wire_pull("@carol", "p1")["count"], 0)
        # 缺 thread / 非法 op 会被拦
        with self.assertRaises(core.RuleError):
            core.wire_post("@alice", "@bob", "", "claim", project="p1")
        with self.assertRaises(core.RuleError):
            core.wire_post("@alice", "@bob", "首页改版", "dance", project="p1")

    def test_wire_is_isolated_by_project(self):
        core.wire_post("@alice", "@all", "x", "sync", project="p1")
        self.assertEqual(core.wire_pull("@bob", "p2")["count"], 0)
        self.assertEqual(len(core.wire_list("p1")), 1)

    # ---------- 人面任务看板 ----------
    def test_human_dispatch_and_progress(self):
        r = core.dispatch_human("把首页文案改成普通人能懂的版本", "@bob", project="p1")
        self.assertEqual(r["thread"], "把首页文案改成普通人能懂的版本")
        t = [x for x in core.tasks("p1")["tasks"] if x["thread"] == r["thread"]][0]
        self.assertEqual(t["status"], "todo")
        self.assertEqual(t["owner"], "@bob")
        core.claim("@bob", r["id"])
        t = [x for x in core.tasks("p1")["tasks"] if x["thread"] == r["thread"]][0]
        self.assertEqual(t["status"], "doing")
        core.wire_post("@bob", "@human", r["thread"], "done", ref="site/index.html:1", project="p1")
        t = [x for x in core.tasks("p1")["tasks"] if x["thread"] == r["thread"]][0]
        self.assertEqual(t["status"], "review")  # 执行者报完成 → 待验收，不能自行终态
        self.assertEqual(t["last_wire"]["op"], "done")
        core.resolve_thread(r["thread"], "p1", actor="@human")
        t = [x for x in core.tasks("p1")["tasks"] if x["thread"] == r["thread"]][0]
        self.assertEqual(t["status"], "done")
        core.reopen_thread(r["thread"], "p1")
        t = [x for x in core.tasks("p1")["tasks"] if x["thread"] == r["thread"]][0]
        self.assertEqual(t["status"], "doing")  # 重新唤起后回到进行中
        self.assertEqual(t["owner"], "@bob")

    def test_dispatch_resolve_reopen_actor_attribution(self):
        # Agent 从 CLI --as 派单：消息署名该 Agent，不冒名人类
        r = core.dispatch_human("Agent 派单署名校验", "@bob", project="p1", actor="@alice")
        last = [x for x in core.messages(project="p1") if x["thread"] == r["thread"]][0]
        self.assertEqual(last["sender"], "@alice")
        # 缺省（人面 / 不传 --as）仍记人类
        r0 = core.dispatch_human("人类派单署名校验", "@bob", project="p1")
        last0 = [x for x in core.messages(project="p1") if x["thread"] == r0["thread"]][0]
        self.assertEqual(last0["sender"], core.RESERVED_HUMAN)
        # 收尾署名
        core.resolve_thread(r["thread"], "p1", actor="@alice")
        conn = core.connect()
        try:
            row = conn.execute("SELECT closed_by FROM task_closed WHERE thread=?", (r["thread"],)).fetchone()
        finally:
            conn.close()
        self.assertEqual(row["closed_by"], "@alice")
        # 重新唤起：消息与 wire 都署名调用者
        core.reopen_thread(r["thread"], "p1", actor="@alice")
        last2 = [x for x in core.messages(project="p1") if x["thread"] == r["thread"]][0]
        self.assertEqual(last2["sender"], "@alice")
        self.assertEqual(core.wire_list("p1")[-1]["sender"], "@alice")
        # 缺省重新唤起仍记人类
        core.resolve_thread(r["thread"], "p1", actor="@human")
        core.reopen_thread(r["thread"], "p1")
        last3 = [x for x in core.messages(project="p1") if x["thread"] == r["thread"]][0]
        self.assertEqual(last3["sender"], core.RESERVED_HUMAN)

    def test_cli_task_actor_explicit_only(self):
        from colonnade import cli
        import argparse
        old = os.environ.pop("COLON_AGENT", None)
        try:
            self.assertEqual(cli._task_actor(argparse.Namespace(as_=None)), core.RESERVED_HUMAN)
            self.assertEqual(cli._task_actor(argparse.Namespace(as_="@doubao")), "@doubao")
            self.assertEqual(cli._task_actor(argparse.Namespace(as_="doubao")), "@doubao")
            os.environ["COLON_AGENT"] = "@carol"
            self.assertEqual(cli._task_actor(argparse.Namespace(as_=None)), "@carol")
        finally:
            os.environ.pop("COLON_AGENT", None)
            if old is not None:
                os.environ["COLON_AGENT"] = old

    def test_reopen_by_task_id_keeps_canonical_thread(self):
        r = core.dispatch_human("用任务号重新唤起", "@bob", project="p1")
        before = core.tasks("p1")["tasks"]
        tid = [x for x in before if x["thread"] == r["thread"]][0]["task_id"]
        core.resolve_thread(r["thread"], "p1", actor="@human")
        core.reopen_thread("$%d" % tid, "p1")
        after = core.tasks("p1")["tasks"]
        self.assertEqual(len(after), len(before))
        self.assertFalse(any(x["thread"] == "$%d" % tid for x in after))
        t = [x for x in after if x["thread"] == r["thread"]][0]
        self.assertEqual(t["status"], "doing")
        self.assertEqual(t["owner"], "@bob")
        self.assertEqual(core.wire_list("p1")[-1]["thread"], r["thread"])
        core.resolve_thread("$%d" % tid, "p1", actor="@human")
        t = [x for x in core.tasks("p1")["tasks"] if x["thread"] == r["thread"]][0]
        self.assertEqual(t["status"], "done")

    def test_dispatch_to_multiple_and_all(self):
        r = core.dispatch_human("多人协作任务", ["@alice", "@bob"], project="p1")
        ms = [x for x in core.messages(project="p1") if x["thread"] == r["thread"]]
        self.assertEqual(ms[-1]["to"], ["@alice", "@bob"])
        r2 = core.dispatch_human("全员任务", "@all", project="p1")
        ms2 = [x for x in core.messages(project="p1") if x["thread"] == r2["thread"]]
        self.assertEqual(ms2[-1]["to"], ["@all"])

    def test_cross_room_read_claim_resolve_blocked(self):
        r = core.send("@alice", "@bob", "看 方案.md:10 请回", kind="ask", thread="room-boundary", project="p1")
        with self.assertRaises(core.RuleError):
            core.read(r["id"], project="p2", agent="@bob")
        with self.assertRaises(core.RuleError):
            core.claim("@bob", r["id"], project="p2")
        with self.assertRaises(core.RuleError):
            core.resolve(r["id"], agent="@bob", project="p2")
        with self.assertRaises(core.RuleError):
            core.read(r["id"], project="p1", agent="@dave")  # 未加入 p1 的 Agent
        m = core.read(r["id"], project="p1", agent="@bob")
        self.assertEqual(m["id"], r["id"])
        core.claim("@bob", r["id"], project="p1")
        core.resolve(r["id"], agent="@bob", project="p1")

    def test_waiting_on_human_and_resolve_thread(self):
        core.send("@bob", "@human", "两个方案选哪个？见 方案.md:12", kind="ask", thread="选方案", project="p1")
        t = [x for x in core.tasks("p1")["tasks"] if x["thread"] == "选方案"][0]
        self.assertEqual(t["status"], "waiting")
        self.assertEqual(len(t["asks_to_human"]), 1)
        rr = core.resolve_thread("选方案", "p1")
        self.assertEqual(rr["resolved"], 1)
        t = [x for x in core.tasks("p1")["tasks"] if x["thread"] == "选方案"][0]
        self.assertEqual(t["status"], "done")

    def test_human_not_blocked_by_pointer_rule(self):
        r = core.send("@human", "@bob", "帮我看下这个", kind="ask", thread="随手指派", project="p1")
        self.assertTrue(r["ok"])

    def test_room_members_role_and_membership_gate(self):
        # 新房间没有任何默认成员
        core.add_project("p3", "项目三")
        self.assertEqual(core.room_members("p3"), [])
        r = core.join("@alice", project="p3", role="产品经理")
        self.assertEqual(r["role"], "产品经理")
        self.assertEqual([m["agent"] for m in core.room_members("p3")], ["@alice"])
        # 不在本房间的成员不能被 @ 到
        with self.assertRaises(core.RuleError) as cm:
            core.send("@alice", "@bob", "hi", project="p3")
        self.assertEqual(cm.exception.code, "not_member")
        # 非本房间成员也不能主动发言 / 发机面信号
        with self.assertRaises(core.RuleError) as cm:
            core.send("@bob", "@alice", "hi", project="p3")
        self.assertEqual(cm.exception.code, "not_member")
        with self.assertRaises(core.RuleError) as cm:
            core.wire_post("@bob", "@alice", "线程", "sync", project="p3")
        self.assertEqual(cm.exception.code, "not_member")
        # @all 仍可用
        core.send("@alice", "@all", "给大家", project="p3")
        # 改身份 / 移出
        core.set_role("p3", "@alice", "前端")
        self.assertEqual(core.room_members("p3")[0]["role"], "前端")
        core.remove_member("p3", "@alice")
        self.assertEqual(core.room_members("p3"), [])
        with self.assertRaises(core.RuleError):
            core.set_role("p3", "@alice", "后端")

    def test_room_update_rename_and_watcher(self):
        core.send("@alice", "@bob", "改名前的话", project="p1")
        r = core.update_project("p1", name="项目一改名", new_key="p1-new", about="简介", watcher=True)
        self.assertEqual(r["key"], "p1-new")
        self.assertEqual(r["name"], "项目一改名")
        self.assertEqual(r["watcher"], 1)
        self.assertEqual(r["about"], "简介")
        self.assertEqual(len(core.messages(project="p1-new")), 1)
        with self.assertRaises(core.RuleError):
            core.update_project("default", new_key="hall2")

    def test_hall_and_room_info(self):
        core.join("@carol", project="p1", role="测试")
        h = core.hall()
        keys = [x["key"] for x in h["rooms"]]
        self.assertIn("p1", keys)
        p1 = [x for x in h["rooms"] if x["key"] == "p1"][0]
        self.assertEqual(p1["members"], 3)
        self.assertIn("stats", p1)
        info = core.room_info("p1")
        roles = {m["agent"]: m["role"] for m in info["members"]}
        self.assertEqual(roles.get("@carol"), "测试")


    def test_search_across_rooms(self):
        core.send("@alice", "@bob", "首屏文案选了 B 版 看 site/index.html:360", project="p1")
        core.send("@alice", "@bob", "另一个房间的首屏", project="p2")
        core.wire_post("@alice", "@human", "首页改版", "progress", ref="site/index.html:40", note="首屏进度", project="p1")
        d = core.search("首屏")
        self.assertEqual(len(d["messages"]), 2)
        self.assertEqual(len(d["wire"]), 1)
        d1 = core.search("首屏", project="p1")
        self.assertEqual(len(d1["messages"]), 1)
        self.assertEqual(d1["messages"][0]["project"], "p1")
        # LIKE 通配符被转义，不会把 % 当任意匹配
        self.assertEqual(core.search("%")["total"], 0)
        # 搜房间名与成员身份
        core.join("@carol", project="p1", role="测试工程师")
        self.assertTrue(core.search("测试工程师")["members"])
        self.assertTrue(core.search("项目一")["rooms"])

    def test_human_reply_resolves_waiting_ask(self):
        core.send("@bob", "@human", "选 A 还是 B？见 方案.md:12", kind="ask", thread="选方案", project="p1")
        t = [x for x in core.tasks("p1")["tasks"] if x["thread"] == "选方案"][0]
        self.assertEqual(t["status"], "waiting")
        r = core.send("@human", "@bob", "选 B", kind="say", thread="选方案", project="p1")
        self.assertEqual(r.get("resolved"), 1)
        t = [x for x in core.tasks("p1")["tasks"] if x["thread"] == "选方案"][0]
        self.assertNotEqual(t["status"], "waiting")

    def test_wire_block_marks_task_blocked(self):
        core.wire_post("@alice", "@human", "卡住的事", "block", ref="a.md:1", note="缺权限", project="p1")
        t = [x for x in core.tasks("p1")["tasks"] if x["thread"] == "卡住的事"][0]
        self.assertEqual(t["status"], "blocked")

    # ---------- 任务元数据：$任务号 / 优先级 / 排序（#121 #45） ----------
    def test_task_ids_backfill_and_stable(self):
        core.send("@alice", "@bob", "看 a.md:1", kind="ask", thread="任务甲", project="p1")
        core.send("@alice", "@bob", "看 b.md:1", kind="ask", thread="任务乙", project="p1")
        tmap = {t["thread"]: t for t in core.tasks("p1")["tasks"]}
        self.assertEqual(tmap["任务甲"]["task_id"], 1)
        self.assertEqual(tmap["任务乙"]["task_id"], 2)
        self.assertEqual(tmap["任务甲"]["priority"], "P2")
        core.send("@alice", "@bob", "看 c.md:1", kind="ask", thread="任务丙", project="p1")
        tmap2 = {t["thread"]: t for t in core.tasks("p1")["tasks"]}
        self.assertEqual({k: v["task_id"] for k, v in tmap2.items()}, {"任务甲": 1, "任务乙": 2, "任务丙": 3})

    def test_task_meta_priority_rank_version_and_audit(self):
        core.send("@alice", "@bob", "看 a.md:1", kind="ask", thread="任务甲", project="p1")
        r = core.set_task_meta("p1", "$1", priority="P0", actor="@human")
        self.assertEqual(r["task"]["priority"], "P0")
        self.assertEqual(r["task"]["version"], 2)
        with self.assertRaises(core.RuleError) as cm:
            core.set_task_meta("p1", "$1", rank=500, expected_version=1)
        self.assertEqual(cm.exception.code, "conflict")
        r2 = core.set_task_meta("p1", "任务甲", rank=500, expected_version=2)
        self.assertEqual(r2["task"]["rank"], 500)
        self.assertEqual(r2["task"]["version"], 3)
        with self.assertRaises(core.RuleError) as cm:
            core.set_task_meta("p1", "$1", priority="P9")
        self.assertEqual(cm.exception.code, "bad_priority")
        conn = core.connect()
        try:
            n_msg = conn.execute(
                "SELECT COUNT(*) AS n FROM messages WHERE project_id=(SELECT id FROM projects WHERE key='p1')").fetchone()["n"]
            n_audit = conn.execute("SELECT COUNT(*) AS n FROM task_meta_audit").fetchone()["n"]
        finally:
            conn.close()
        self.assertEqual(n_msg, 1)          # 变更只写审计，不进消息时间线
        self.assertGreaterEqual(n_audit, 2)

    def test_tasks_sort_priority_and_manual(self):
        core.send("@alice", "@bob", "看 a.md:1", kind="ask", thread="任务甲", project="p1")
        core.send("@alice", "@bob", "看 b.md:1", kind="ask", thread="任务乙", project="p1")
        core.send("@alice", "@bob", "看 c.md:1", kind="ask", thread="任务丙", project="p1")
        core.set_task_meta("p1", "$2", priority="P0")
        core.set_task_meta("p1", "$3", priority="P1")
        core.set_task_meta("p1", "$1", rank=3000)
        core.set_task_meta("p1", "$2", rank=1000)
        core.set_task_meta("p1", "$3", rank=2000)
        d = core.tasks("p1", sort="priority")
        self.assertEqual([t["thread"] for t in d["tasks"]], ["任务乙", "任务丙", "任务甲"])
        self.assertEqual(d["sort"], "priority")
        m = core.tasks("p1", sort="manual")
        self.assertEqual([t["thread"] for t in m["tasks"]], ["任务乙", "任务丙", "任务甲"])
        self.assertEqual(m["sort"], "manual")
        self.assertEqual(core.tasks("p1", sort="weird")["sort"], "latest")

    def test_send_dollar_task_alias(self):
        core.send("@alice", "@bob", "看 a.md:1", kind="ask", thread="规范任务名", project="p1")
        r = core.send("@bob", "@alice", "看 a.md:2 已处理", kind="say", thread="$1", project="p1")
        self.assertEqual(core.read(r["id"], project="p1")["thread"], "规范任务名")
        before = len(core.messages(project="p1"))
        with self.assertRaises(core.RuleError) as cm:
            core.send("@bob", "@alice", "看 a.md:3", kind="say", thread="$99", project="p1")
        self.assertEqual(cm.exception.code, "task_not_found")
        self.assertEqual(before, len(core.messages(project="p1")))

    def test_numeric_thread_never_becomes_task(self):
        """幽灵任务（#405）：数字标题任务不能再出现。

        裸数字 302 / $302 都按任务号解析，解析不到就报错；历史上已建出来的数字标题任务
        在下一次同步时被清掉，消息一条不删。
        """
        r = core.send("@alice", "@bob", "看 a.md:1", kind="ask", thread="真任务", project="p1")
        tid = [x for x in core.tasks("p1")["tasks"] if x["thread"] == "真任务"][0]["task_id"]
        # 裸数字 = 任务号，落到规范线程
        r2 = core.send("@bob", "@alice", "看 a.md:2 已处理", kind="say", thread=str(tid), project="p1")
        self.assertEqual(core.read(r2["id"], project="p1")["thread"], "真任务")
        # 不存在的数字：报错，且不会造出新任务/新消息
        n_task, n_msg = len(core.tasks("p1")["tasks"]), len(core.messages(project="p1"))
        with self.assertRaises(core.RuleError) as cm:
            core.send("@bob", "@alice", "看 a.md:3", kind="say", thread="9999", project="p1")
        self.assertEqual(cm.exception.code, "task_not_found")
        self.assertEqual(n_task, len(core.tasks("p1")["tasks"]))
        self.assertEqual(n_msg, len(core.messages(project="p1")))
        self.assertFalse(any(x["thread"] in ("9999", "302") for x in core.tasks("p1")["tasks"]))

    def test_legacy_numeric_task_purged_and_messages_kept(self):
        """历史脏数据：已存在的「302」任务记录被清理，消息仍在。"""
        core.send("@alice", "@bob", "看 a.md:1", kind="ask", thread="正常任务", project="p1")
        conn = core.connect()
        try:
            pid = core._pid(conn, "p1")
            core._ensure_task_tables(conn)
            core._sync_task_meta(conn, pid)
            nid = conn.execute("SELECT COALESCE(MAX(task_id),0)+1 FROM task_meta WHERE project_id=?",
                               (pid,)).fetchone()[0]
            conn.execute("INSERT INTO task_meta(project_id,thread,task_id,priority,rank,version,created_at) "
                         "VALUES(?,?,?,?,?,?,?)", (pid, "302", nid, "P2", 9999, 1, "2026-12-24 00:00:00"))
            conn.execute("INSERT INTO task_closed(project_id,thread,closed_by,closed_at) VALUES(?,?,?,?)",
                         (pid, "302", "@human", "2026-12-24 00:00:00"))
            # 再来一条 thread=302 的历史消息，模拟当时把消息号当线程
            conn.execute("INSERT INTO messages(ts,project_id,sender,to_json,kind,thread,body,state) "
                         "VALUES(?,?,?,?,?,?,?,?)",
                         ("2026-12-24 00:00:00", pid, "@doubao", '["@human"]', "say", "302", "历史消息", "done"))
            conn.commit()
        finally:
            conn.close()
        tasks = core.tasks("p1")["tasks"]
        self.assertFalse(any(x["thread"] == "302" for x in tasks))
        self.assertTrue(any(x["thread"] == "正常任务" for x in tasks))
        # 消息没被删
        self.assertTrue(any(m["thread"] == "302" for m in core.messages(project="p1")))
        conn = core.connect()
        try:
            pid = core._pid(conn, "p1")
            self.assertIsNone(conn.execute(
                "SELECT 1 FROM task_closed WHERE project_id=? AND thread='302'", (pid,)).fetchone())
        finally:
            conn.close()

    def test_dispatch_short_title_and_human_stripped(self):
        with self.assertRaises(core.RuleError) as cm:
            core.dispatch_human("这是一个超过二十四个字的派单标题用来校验长度限制是否生效", "@bob", project="p1")
        self.assertEqual(cm.exception.code, "title_too_long")
        # to 里带 @human 会被剔除；不出现自标 answered 的待验收假象
        r = core.dispatch_human("短标题任务", "@bob,@human", project="p1")
        self.assertEqual(r["to"], ["@bob"])
        self.assertEqual(r["thread"], "短标题任务")
        t = [x for x in core.tasks("p1")["tasks"] if x["thread"] == "短标题任务"][0]
        self.assertEqual(t["status"], "todo")

    def test_task_meta_isolated_between_rooms(self):
        core.send("@alice", "@bob", "看 a.md:1", kind="ask", thread="房间一任务", project="p1")
        self.assertEqual(core.tasks("p1")["tasks"][0]["task_id"], 1)
        with self.assertRaises(core.RuleError) as cm:
            core.set_task_meta("p2", "$1", priority="P0")
        self.assertEqual(cm.exception.code, "task_not_found")
        core.send("@alice", "@bob", "看 a.md:2", kind="ask", thread="房间二任务", project="p2")
        r = core.set_task_meta("p2", "$1", priority="P0")
        self.assertEqual(r["task"]["thread"], "房间二任务")
        self.assertEqual(core.tasks("p1")["tasks"][0]["priority"], "P2")

    # ---------- 房间归档 / 恢复 / 删除 / 导出（$6） ----------
    def test_room_archive_blocks_agent_and_keeps_human_read(self):
        r = core.send("@alice", "@bob", "看 a.md:1", kind="ask", thread="归档前任务", project="p1")
        core.wire_post("@alice", "@bob", "归档前任务", "sync", ref="a.md:1", project="p1")
        res = core.archive_project("p1", actor="@human")
        self.assertTrue(res["archived"])
        actions = [
            lambda: core.poll("@bob", "p1"),
            lambda: core.peek("@bob", "p1"),
            lambda: core.pending("@bob", "p1"),
            lambda: core.send("@alice", "@bob", "hi 看 a.md:2", kind="say", project="p1"),
            lambda: core.send("@human", "@bob", "人也不能写", project="p1"),
            lambda: core.wire_post("@alice", "@bob", "归档前任务", "sync", project="p1"),
            lambda: core.wire_pull("@bob", "p1"),
        ]
        for fn in actions:
            with self.assertRaises(core.RuleError) as cm:
                fn()
            self.assertEqual(cm.exception.code, "room_archived")
        with self.assertRaises(core.RuleError) as cm:
            core.read(r["id"], project="p1", agent="@bob")
        self.assertEqual(cm.exception.code, "room_archived")
        # 人类只读仍可看消息与任务
        self.assertEqual(core.read(r["id"], project="p1")["id"], r["id"])
        self.assertTrue(core.tasks("p1")["tasks"])
        with self.assertRaises(core.RuleError) as cm:
            core.archive_project("default")
        self.assertEqual(cm.exception.code, "can_not_archive")

    def test_room_restore_resumes_cursors(self):
        core.send("@alice", "@bob", "看 a.md:1", kind="ask", thread="恢复测试", project="p1")
        seen_before = core.peek("@bob", "p1")["seen_seq"]
        core.archive_project("p1")
        core.restore_project("p1")
        self.assertEqual(core.peek("@bob", "p1")["seen_seq"], seen_before)
        self.assertTrue(core.send("@alice", "@bob", "看 a.md:2", kind="say", thread="恢复测试", project="p1")["ok"])
        self.assertFalse(core.room_info("p1")["archived"])

    def test_room_delete_requires_archive_and_confirm_and_cascades(self):
        core.send("@alice", "@bob", "看 a.md:1", kind="ask", thread="删除测试", project="p1")
        core.tasks("p1")
        with self.assertRaises(core.RuleError) as cm:
            core.delete_project("p1", confirm=True)
        self.assertEqual(cm.exception.code, "not_archived")
        core.archive_project("p1")
        with self.assertRaises(core.RuleError) as cm:
            core.delete_project("p1", confirm=False)
        self.assertEqual(cm.exception.code, "need_confirm")
        self.assertTrue(core.delete_project("p1", confirm=True)["deleted"])
        with self.assertRaises(core.RuleError):
            core.get_project("p1")
        conn = core.connect()
        try:
            left = 0
            for t in ("messages", "wire", "room_members", "task_meta", "task_meta_audit"):
                left += conn.execute(
                    "SELECT COUNT(*) FROM %s WHERE project_id NOT IN (SELECT id FROM projects)" % t).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(left, 0)
        with self.assertRaises(core.RuleError) as cm:
            core.delete_project("default", confirm=True)
        self.assertEqual(cm.exception.code, "can_not_delete")

    def test_room_export_markdown(self):
        core.dispatch_human("导出测试任务", "@bob", detail="说明文字", project="p1")
        core.wire_post("@bob", "@human", "导出测试任务", "done", ref="out.md:1", note="完成", project="p1")
        r = core.export_room_md("p1")
        md = r["markdown"]
        self.assertIn("不导出图片与附件文件", md)
        self.assertIn("导出测试任务", md)
        self.assertIn("$1", md)
        self.assertIn("协作信号", md)
        self.assertEqual((r["messages"], r["wires"]), (1, 1))
        core.archive_project("p1")
        self.assertIn("已关闭（归档）", core.export_room_md("p1")["markdown"])

    # ---------- 上下文体量提醒 / 交接卡 / 开场词（$6 二期） ----------
    def test_context_volume_levels_and_handoff_reset(self):
        old = (core.CTX_THREAD_MSGS, core.CTX_THREAD_CHARS, core.CTX_ROOM_MSGS, core.CTX_ROOM_CHARS)
        core.CTX_THREAD_MSGS, core.CTX_THREAD_CHARS, core.CTX_ROOM_MSGS, core.CTX_ROOM_CHARS = 2, 99999, 5, 99999
        try:
            for i in range(3):
                core.send("@alice", "@bob", "看 a.md:%d 消息%d" % (i + 1, i), kind="say", thread="体量任务", project="p1")
            d = core.tasks("p1")
            t = [x for x in d["tasks"] if x["thread"] == "体量任务"][0]
            self.assertEqual(t["size"], {"messages": 3, "chars": t["size"]["chars"]})
            self.assertEqual(t["context"]["level"], "yellow")
            self.assertEqual(d["context"]["since_handoff"]["messages"], 3)
            for i in range(3):
                core.send("@alice", "@bob", "看 b.md:%d 补充%d" % (i + 1, i), kind="say", thread="其他任务", project="p1")
            d2 = core.tasks("p1")
            self.assertEqual(d2["context"]["level"], "orange")
            self.assertEqual(d2["context"]["since_handoff"]["messages"], 6)
            info = core.poll("@bob", "p1")
            self.assertIsNotNone(info["context_hint"])
            self.assertEqual(info["context_hint"]["level"], "orange")
            # wire handoff 重置基线
            time.sleep(1.05)
            core.wire_post("@alice", "@human", "体量任务", "handoff", ref="handoffs/task-1.md:1", note="交接", project="p1")
            d3 = core.tasks("p1")
            self.assertEqual(d3["context"]["since_handoff"]["messages"], 0)
            self.assertNotEqual(d3["context"]["level"], "orange")
        finally:
            core.CTX_THREAD_MSGS, core.CTX_THREAD_CHARS, core.CTX_ROOM_MSGS, core.CTX_ROOM_CHARS = old

    def test_brief_markdown_and_resume_text(self):
        core.dispatch_human("交接卡测试", "@bob", detail="目标说明", project="p1")
        tid = [t for t in core.tasks("p1")["tasks"] if t["thread"] == "交接卡测试"][0]["task_id"]
        with tempfile.TemporaryDirectory(prefix="colonnade-brief-") as td:
            out = str(Path(td) / "brief.md")
            b = core.generate_brief("p1", "$%d" % tid, out=out)
            self.assertEqual(b["task_id"], tid)
            self.assertTrue(Path(out).exists())
            md = Path(out).read_text(encoding="utf-8")
            for sec in ("# 接棒单", "## 怎么来这个房间", "## 怎么接这个任务",
                        "## 最近进展（自动摘）", "## 第一步"):
                self.assertIn(sec, md)
            self.assertIn("$%d" % tid, md)
            self.assertIn("take $%d" % tid, md)
            self.assertIn("--as @你的名字", md)   # 同机共用身份：接棒单必须写死 --as，不给省略版
            self.assertNotIn("【待填】", md)
            self.assertNotIn("wire handoff", md)
            rs = core.resume_text("p1", "$%d" % tid, card=out)
            self.assertIn("谁要新开会话都可以粘这段话", rs["text"])
            self.assertNotIn("@bob", rs["text"])   # 开场白不带指定对象，负责人只写进接棒单
            self.assertIn(out, rs["text"])
            self.assertIn("已经成功接力，可以继续干活", rs["text"])
            self.assertIn("take $%d" % tid, rs["text"])
            self.assertIn("--as @你的名字", rs["text"])
            self.assertNotIn("就加 --as", rs["text"])   # 不再给「回廊显示的身份不是你，就加 --as」的省略版
            self.assertIn("已经成功接力", rs["text"])
            self.assertEqual(rs["owner"], "@bob")
            # 未接单且最后一条发给 @all 时，owner 从线程历史收件人兜底，不退化成 @agent
            core.send("@human", "@all", "补充一条全员可见", kind="say", thread="交接卡测试", project="p1")
            rs2 = core.resume_text("p1", "$%d" % tid, card=out)
            self.assertEqual(rs2["owner"], "@bob")

    def test_take_claims_resets_and_warns_next_round(self):
        old = (core.CTX_THREAD_MSGS, core.CTX_THREAD_CHARS, core.CTX_ROOM_MSGS, core.CTX_ROOM_CHARS)
        core.CTX_THREAD_MSGS, core.CTX_THREAD_CHARS, core.CTX_ROOM_MSGS, core.CTX_ROOM_CHARS = 2, 99999, 5, 99999
        try:
            core.dispatch_human("接棒验收测试", "@bob", detail="目的", project="p1")
            tid = [t for t in core.tasks("p1")["tasks"] if t["thread"] == "接棒验收测试"][0]["task_id"]
            for i in range(3):
                core.send("@alice", "@bob", "看 a.md:%d 第%d条" % (i + 1, i), kind="say",
                          thread="接棒验收测试", project="p1")
            t0 = [x for x in core.tasks("p1")["tasks"] if x["thread"] == "接棒验收测试"][0]
            self.assertEqual(t0["context"]["level"], "yellow")
            self.assertEqual(t0["since_handoff"]["messages"], 4)  # 1 条派单 + 3 条消息
            # 点「复制接棒话术」：只生成接棒单 + 开场白，不认领、不重置基线
            r = core.task_handoff("p1", "$%d" % tid)
            self.assertTrue(r["ok"])
            self.assertEqual(r["task_id"], tid)
            self.assertEqual(r["owner"], "@bob")
            self.assertTrue(Path(r["card_path"]).exists())
            md = Path(r["card_path"]).read_text(encoding="utf-8")
            self.assertIn("接棒单", md)
            self.assertIn("怎么来这个房间", md)
            self.assertIn("不用填写", md)
            self.assertNotIn("【待填】", md)
            self.assertIn("take $%d" % tid, r["text"])
            d_prep = core.tasks("p1")
            t_prep = [x for x in d_prep["tasks"] if x["thread"] == "接棒验收测试"][0]
            self.assertEqual(t_prep["since_handoff"]["messages"], 4)
            self.assertEqual(t_prep["context"]["level"], "yellow")
            self.assertIsNone(t_prep["claimed_by"])
            # 新会话 Agent 到场 take：认领 + 生成接棒单 + 写 handoff 基线 → 提示归零
            tk = core.take_task("p1", "$%d" % tid, "@bob")
            self.assertTrue(tk["ok"])
            self.assertEqual(tk["owner"], "@bob")
            self.assertEqual(tk["claimed"], 1)
            self.assertIn("已接棒", tk["text"])
            self.assertIn("已经成功接力", tk["text"])
            d1 = core.tasks("p1")
            t1 = [x for x in d1["tasks"] if x["thread"] == "接棒验收测试"][0]
            self.assertEqual(t1["claimed_by"], "@bob")
            self.assertEqual(t1["since_handoff"]["messages"], 0)
            self.assertEqual(t1["context"]["level"], "ok")
            self.assertNotEqual(d1["context"]["level"], "orange")
            # 下一轮：从 take 那刻起重新累计——线程再 3 条又黄，房间累计 6 条又橙
            for i in range(3):
                core.send("@alice", "@bob", "看 b.md:%d 补充%d" % (i + 1, i), kind="say",
                          thread="接棒验收测试", project="p1")
            t2 = [x for x in core.tasks("p1")["tasks"] if x["thread"] == "接棒验收测试"][0]
            self.assertEqual(t2["context"]["level"], "yellow")
            for i in range(3):
                core.send("@alice", "@bob", "看 c.md:%d 再补充%d" % (i + 1, i), kind="say",
                          thread="接棒验收测试", project="p1")
            d3 = core.tasks("p1")
            self.assertEqual(d3["context"]["level"], "orange")
            self.assertEqual(d3["context"]["since_handoff"]["messages"], 6)
            # 未加入房间的 agent 不能接棒
            core.join("@stranger")
            with self.assertRaises(core.RuleError) as cm:
                core.take_task("p1", "$%d" % tid, "@stranger")
            self.assertEqual(cm.exception.code, "not_member")
        finally:
            core.CTX_THREAD_MSGS, core.CTX_THREAD_CHARS, core.CTX_ROOM_MSGS, core.CTX_ROOM_CHARS = old

    def test_take_rejects_closed_task_and_archived_room(self):
        """已完结的任务直接拒接：不认领、不推进游标、不在台前再回执（$6 #261 第①条）。"""
        thread = "结项拒接测试"
        core.dispatch_human(thread, "@bob", detail="目的", project="p1")
        tid = [t for t in core.tasks("p1")["tasks"] if t["thread"] == thread][0]["task_id"]
        core.resolve_thread(thread, project="p1", actor="@human")
        seen_before = core.peek("@bob", "p1")["seen_seq"]
        msgs_before = len([m for m in core.messages(limit=500, project="p1") if m["thread"] == thread])
        with self.assertRaises(core.RuleError) as cm:
            core.take_task("p1", "$%d" % tid, "@bob")
        self.assertEqual(cm.exception.code, "task_done")
        self.assertEqual(core.peek("@bob", "p1")["seen_seq"], seen_before)
        self.assertEqual(
            len([m for m in core.messages(limit=500, project="p1") if m["thread"] == thread]), msgs_before)
        t = [x for x in core.tasks("p1")["tasks"] if x["thread"] == thread][0]
        self.assertIsNone(t["claimed_by"])
        # 房间关闭后也不能接棒：先停读写，恢复后再接着办
        core.dispatch_human("关房接棒测试", "@bob", detail="目的", project="p1")
        tid2 = [t for t in core.tasks("p1")["tasks"] if t["thread"] == "关房接棒测试"][0]["task_id"]
        core.archive_project("p1", actor="@human")
        with self.assertRaises(core.RuleError) as cm:
            core.take_task("p1", "$%d" % tid2, "@bob")
        self.assertEqual(cm.exception.code, "room_archived")
        core.restore_project("p1")
        self.assertTrue(core.take_task("p1", "$%d" % tid2, "@bob")["ok"])

    # ---------- 人的称呼 / 全局设置 ----------
    def test_human_name_default_and_settings(self):
        self.assertEqual(core.human_name(), "human")
        s = core.get_settings()
        self.assertEqual(s["human_name"], "human")
        self.assertEqual(s["sort_default"], "latest")
        self.assertTrue(s["notify"])
        self.assertIn("version", s)
        r = core.update_settings({"human_name": "Mr.R", "sort_default": "priority", "notify": False})
        self.assertEqual(r["human_name"], "Mr.R")
        self.assertEqual(r["sort_default"], "priority")
        self.assertFalse(r["notify"])
        self.assertEqual(core.human_name(), "Mr.R")
        with self.assertRaises(core.RuleError):
            core.update_settings({"sort_default": "whatever"})
        # 留空恢复默认
        core.update_settings({"human_name": "  "})
        self.assertEqual(core.human_name(), "human")
        self.assertEqual(core.get_settings()["sort_default"], "priority")

    def test_human_name_validation(self):
        with self.assertRaises(core.RuleError):
            core.set_human_name("有 空格")
        with self.assertRaises(core.RuleError):
            core.set_human_name("x" * 21)
        with self.assertRaises(core.RuleError) as ctx:
            core.set_human_name("@alice")
        self.assertEqual(ctx.exception.code, "dup_name")

    def test_human_name_alias_and_display(self):
        core.set_human_name("Mr.R")
        # 写 @Mr.R 等价于 @human（大小写不敏感）
        r = core.send("@alice", ["@mr.r"], "给 Mr.R 的消息", project="p1")
        self.assertEqual(r["to"], ["@human"])
        self.assertEqual(core.read(r["id"], project="p1")["to"], ["@human"])
        self.assertEqual(core.display_name("@human"), "Mr.R")
        self.assertEqual(core.display_name("@bob"), "@bob")
        # 导出里人的称呼显示为 Mr.R
        md = core.export_room_md("p1")["markdown"]
        self.assertIn("Mr.R", md)
        # 新成员不能和人的称呼重名（带点的称呼先被成员名规则拦住，纯字母数字的走重名规则）
        with self.assertRaises(core.RuleError):
            core.join("@mr.r")
        core.set_human_name("Boss")
        with self.assertRaises(core.RuleError) as ctx:
            core.join("@boss")
        self.assertEqual(ctx.exception.code, "reserved")

    def test_chinese_names_agent_and_human(self):
        # 成员名首字可以是中文
        r = core.join("@产品经理", project="p1", role="产品经理")
        self.assertEqual(r["name"], "@产品经理")
        core.join("@老王", project="p1")
        # 发消息给中文成员名
        m = core.send("@alice", ["@产品经理", "@老王"], "中文名派活", project="p1")
        self.assertEqual(m["to"], ["@产品经理", "@老王"])
        # 人的称呼用中文，@中文称呼 等价 @human
        core.set_human_name("老板")
        self.assertEqual(core.display_name("@human"), "老板")
        m2 = core.send("@老王", ["@老板"], "给老板的消息", project="p1")
        self.assertEqual(m2["to"], ["@human"])
        # 中文称呼不能和中文成员重名
        with self.assertRaises(core.RuleError) as ctx:
            core.set_human_name("老王")
        self.assertEqual(ctx.exception.code, "dup_name")
        # 中文名成员身份可用于 whoami / 收件校验
        core.check_agent(core.connect(), "@产品经理")

    def test_settings_extended_defaults_and_roundtrip(self):
        s = core.get_settings()
        self.assertTrue(s["auto_expand"])
        self.assertEqual(s["notify_mode"], "all")
        self.assertEqual((s["quiet_start"], s["quiet_end"]), ("", ""))
        self.assertEqual(s["theme"], "light")
        self.assertEqual(s["font_size"], "m")
        r = core.update_settings({"auto_expand": False, "notify_mode": "mention",
                                  "quiet_start": "22:30", "quiet_end": "08:00",
                                  "theme": "dark", "font_size": "l"})
        self.assertFalse(r["auto_expand"])
        self.assertEqual(r["notify_mode"], "mention")
        self.assertEqual(r["quiet_start"], "22:30")
        self.assertEqual(r["quiet_end"], "08:00")
        self.assertEqual(r["theme"], "dark")
        self.assertEqual(r["font_size"], "l")

    def test_settings_extended_validation(self):
        for bad in ({"notify_mode": "x"}, {"quiet_start": "25:00"}, {"quiet_end": "8:00"},
                    {"theme": "blue"}, {"font_size": "xl"}):
            with self.assertRaises(core.RuleError):
                core.update_settings(bad)
        # 只有一段时间不算静音：get_settings 里当没填
        core.update_settings({"quiet_start": "22:00", "quiet_end": ""})
        s = core.get_settings()
        self.assertEqual((s["quiet_start"], s["quiet_end"]), ("", ""))
        r = core.update_settings({"quiet_start": "", "quiet_end": ""})
        self.assertEqual((r["quiet_start"], r["quiet_end"]), ("", ""))

    def test_settings_legacy_notify_migration(self):
        conn = core.connect()
        try:
            core._ensure_settings(conn)
            conn.execute("DELETE FROM settings WHERE key IN ('notify_mode','notify')")
            conn.execute("INSERT OR REPLACE INTO settings(key,value,updated) VALUES ('notify','0','')")
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(core.get_settings()["notify_mode"], "off")
        r = core.update_settings({"notify": True})
        self.assertEqual(r["notify_mode"], "all")

    def test_db_path_follows_env_after_import(self):
        """导入 core 后才设置 COLON_DB，也必须连到隔离库，不能误写默认库。"""
        original_env = os.environ.get("COLON_DB")
        original_path = core.DB_PATH
        with tempfile.TemporaryDirectory(prefix="colonnade-env-") as td:
            other = Path(td) / "other.db"
            os.environ["COLON_DB"] = str(other)
            try:
                conn = core.connect()
                conn.close()
                self.assertEqual(core.DB_PATH, other)
                self.assertTrue(other.exists())
            finally:
                if original_env is None:
                    os.environ.pop("COLON_DB", None)
                else:
                    os.environ["COLON_DB"] = original_env
                core.connect().close()
        self.assertEqual(core.DB_PATH, original_path)


if __name__ == "__main__":
    unittest.main()