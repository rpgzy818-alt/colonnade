#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""--wake-once 唤醒信封、@ 过滤与单实例锁单测（#60）。"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# 必须在导入 colonnade.core / colonnade.cli 之前锁定隔离库：
# core.DB_PATH 在模块导入时读取 COLON_DB，晚设会误写到用户生产库。
_WAKE_TEST_TMP = tempfile.mkdtemp(prefix="colonnade-wake-test-")
os.environ["COLON_DB"] = str(Path(_WAKE_TEST_TMP) / "test.db")

from colonnade import cli


class WakeOnceTest(unittest.TestCase):
    def test_wake_match_only_self_or_all(self):
        who = "@buddy"
        self.assertTrue(cli._wake_match({"sender": "@human", "to": ["@buddy"]}, who))
        self.assertTrue(cli._wake_match({"sender": "@human", "to": ["@all"]}, who))
        self.assertTrue(cli._wake_match({"sender": "@human", "to": ["@doubao", "@buddy"]}, who))
        self.assertFalse(cli._wake_match({"sender": "@human", "to": ["@doubao"]}, who))
        self.assertFalse(cli._wake_match({"sender": "@buddy", "to": ["@all"]}, who))
        self.assertFalse(cli._wake_match({"sender": "@buddy", "to": ["@buddy"]}, who))
        self.assertTrue(cli._wake_match({"sender": "@human", "to": "@human,@all"}, who))

    def test_format_envelope(self):
        msg = {"id": 42, "sender": "@human", "thread": "任务 A", "to": ["@all"]}
        self.assertEqual(cli._format_wake_envelope(msg, "@buddy"),
                         "[wake] 消息 #42 | @human | thread=任务 A | @all=是")
        msg2 = {"id": 43, "sender": "@human", "thread": None, "to": ["@buddy"]}
        self.assertEqual(cli._format_wake_envelope(msg2, "@buddy"),
                         "[wake] 消息 #43 | @human | thread=- | @all=否")

    def test_wake_envelope_reads_only_and_skips_non_addressed(self):
        peek = {"new": 2, "seen_seq": 10}
        items = [
            {"id": 9, "sender": "@human", "to": ["@buddy"], "thread": "旧"},
            {"id": 11, "sender": "@human", "to": ["@doubao"], "thread": "别人的活"},
            {"id": 12, "sender": "@human", "to": ["@all"], "thread": "全员"},
        ]
        with mock.patch.object(cli, "_http", return_value={"items": items}) as http:
            env = cli._wake_envelope(peek, None, "@buddy", "colonnade")
        self.assertEqual(env, "[wake] 消息 #12 | @human | thread=全员 | @all=是")
        self.assertEqual(http.call_count, 1)
        self.assertIn("/api/messages?", http.call_args[0][1])
        self.assertIn("since=10", http.call_args[0][1])

    def test_single_instance_lock(self):
        with tempfile.TemporaryDirectory() as td:
            old_home = cli.HOME
            cli.HOME = Path(td)
            try:
                path = cli._acquire_wake_lock("@buddy")
                self.assertTrue(path.exists())
                self.assertEqual(int(path.read_text()), os.getpid())
                with self.assertRaises(SystemExit) as cm:
                    cli._acquire_wake_lock("@buddy")
                self.assertIn("不重复挂载", str(cm.exception))
                cli._release_wake_lock(path)
                self.assertFalse(path.exists())

                # 陈旧锁（pid 不存在）自动清理
                path.write_text("99999999", encoding="utf-8")
                path2 = cli._acquire_wake_lock("@buddy")
                self.assertEqual(path2, path)
                self.assertEqual(int(path2.read_text()), os.getpid())
                cli._release_wake_lock(path2)
            finally:
                cli.HOME = old_home


if __name__ == "__main__":
    unittest.main()
