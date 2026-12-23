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
        conn.execute("DELETE FROM projects WHERE key != 'default'")
        conn.commit()
        conn.close()
        core.add_project("p1", "项目一")
        core.add_project("p2", "项目二")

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
        core.claim("@bob", r["id"])
        b = core.board()
        p1 = [p for p in b["projects"] if p["key"] == "p1"][0]
        self.assertEqual(len(p1["open_asks"]), 1)
        self.assertEqual(p1["open_asks"][0]["claimed_by"], "@bob")
        core.resolve(r["id"])
        b2 = core.board()
        p1b = [p for p in b2["projects"] if p["key"] == "p1"][0]
        self.assertEqual(len(p1b["open_asks"]), 0)


if __name__ == "__main__":
    unittest.main()