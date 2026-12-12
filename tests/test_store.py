"""Isolated desktop/native-host protocol and room-selection regressions."""

import json
import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from unittest.mock import patch

from dorm_electricity import store
from dorm_electricity.config import Config, app_dir
from dorm_electricity.desktop import quarter_slot, query_key


class StoreTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=directory.name))
        self.room = Config("00123", "普陀校外公寓", "同普路1号楼", "4", "1402")
        self.job = store.start_job(self.room, False)

    def call(self, kind, **kwargs):
        return store.handle_message({"type": kind, "token": self.job, "browser": "edge", **kwargs})

    def test_query_protocol(self):
        self.assertEqual(self.call("poll")["token"], self.job)
        self.assertFalse(self.call("result", value="12")["ok"])
        result = self.call("claim")
        self.assertEqual(result["config"], self.room.query_fields())
        self.assertFalse(result["keep_edge_open"])
        self.assertFalse(result["interactive"])
        self.assertFalse(self.call("claim")["ok"])
        self.assertIsNone(self.call("poll")["token"])
        self.assertFalse(self.call("result", value="房间 1402")["ok"])
        self.assertTrue(self.call("result", value="0.00")["ok"])
        self.assertEqual(store.job_state(self.job)["value"], "0.00")
        self.assertFalse(self.call("error", message="late reply")["ok"])

    def test_window_preference_reaches_the_worker_separately_from_room_fields(self):
        self.job = store.start_job(replace(self.room, keep_edge_open=True), True)
        result = self.call("claim")
        self.assertTrue(result["keep_edge_open"])
        self.assertEqual(result["config"], self.room.query_fields())

    def test_background_query_poll_does_not_disclose_room_fields(self):
        self.job = store.start_job(replace(self.room, background_query=True), False)
        self.assertEqual(self.call("poll"), {"ok": True, "token": self.job, "background_query": True})
        claim = self.call("claim")
        self.assertTrue(claim["background_query"])
        self.assertFalse(claim["keep_edge_open"])
        self.assertEqual(claim["config"], self.room.query_fields())
        self.assertFalse(store.discard_pending(self.job))
        self.assertTrue(self.call("result", value="12")["ok"])

    def test_jobs_created_before_the_window_preference(self):
        with store.database() as db:
            db.execute("UPDATE job SET config=? WHERE token=?", (json.dumps(self.room.query_fields()), self.job))
        self.assertFalse(self.call("poll")["background_query"])
        claim = self.call("claim")
        self.assertFalse(claim["keep_edge_open"])
        self.assertFalse(claim["background_query"])

    def test_old_room_and_timeout(self):
        old_job = self.job
        self.job = store.start_job(self.room, True)
        self.assertIsNone(store.job_state(old_job))
        self.assertIsNone(self.call("poll")["token"])
        with patch("dorm_electricity.store.time.time", return_value=10**11):
            self.assertFalse(self.call("claim")["ok"])

    def test_only_explicit_edge_host_can_claim_and_change_state(self):
        store.set_setting("extension_ready", True)  # Old non-Edge readiness.
        for kind in ("ready", "poll", "claim", "active", "result", "error"):
            message = {"type": kind, "token": self.job, "value": "999", "message": "wrong host"}
            self.assertFalse(store.handle_message(message)["ok"])
            self.assertFalse(store.handle_message({**message, "browser": "chrome"})["ok"])
        self.assertFalse(store.extension_ready())
        self.assertEqual(self.call("claim")["browser"], "edge")
        self.assertTrue(store.extension_ready())
        self.assertFalse(self.call("result", browser="chrome", value="999")["ok"])
        self.assertTrue(self.call("result", value="23.50")["ok"])

    def test_v014_preserves_edge_settings_and_excludes_chrome_job(self):
        store.set_setting("extension_ready_edge", True)
        store.set_setting("reading", {"value": "14.25", "room_key": "saved"})
        with store.database() as db:
            db.execute("UPDATE job SET browser='chrome'")
        self.assertTrue(store.extension_ready())
        self.assertEqual(store.get_setting("reading"), {"value": "14.25", "room_key": "saved"})
        self.assertIsNone(self.call("poll")["token"])
        self.assertFalse(self.call("claim")["ok"])
        self.assertIsNone(store.job_state(self.job))

    def test_concurrent_hosts_upgrade_old_chrome_job(self):
        path = app_dir() / "state.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("ALTER TABLE job DROP COLUMN browser")
        with ThreadPoolExecutor(max_workers=2) as pool:
            for result in pool.map(self.call, ["poll", "poll"]):
                self.assertIsNone(result["token"])
        self.assertFalse(self.call("claim")["ok"])
        self.job = store.start_job(self.room, False)
        self.assertTrue(self.call("claim")["ok"])

    def test_cancel_rejects_late_reply_and_allows_immediate_retry(self):
        self.assertFalse(self.call("active")["active"])
        self.assertTrue(self.call("claim")["ok"])
        self.assertTrue(self.call("active")["active"])
        store.clear_jobs()
        replacement = store.start_job(self.room, True)
        self.assertFalse(self.call("active")["active"])
        self.assertFalse(self.call("result", value="0.03")["ok"])
        self.assertEqual(store.job_state(replacement)["status"], "pending")
        self.job = replacement
        self.assertTrue(self.call("claim")["ok"])
        with patch("dorm_electricity.store.time.time", return_value=10**11):
            self.assertFalse(self.call("active")["active"])

    def test_rooms_and_slot(self):
        alternate = Config("00123", "普陀校内宿舍", "中北3舍", "1", "3104")
        self.assertEqual(alternate.query_fields()["room"], "3104")
        self.assertNotEqual(query_key(alternate), query_key(self.room))
        for bad in ["", " ", "请选择房间", "3104\n", "1" * 81]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                replace(alternate, room=bad).validate()
        other = Config("00123", "普陀校外公寓", "同普路1号楼", "4", "1403")
        self.assertNotEqual(query_key(other), query_key(self.room))
        slots = [quarter_slot(datetime(2026, 12, 12, 10, minute).timestamp()) for minute in range(60)]
        self.assertEqual(len(set(slots)), 4)
        self.assertEqual([i for i in range(1, 60) if slots[i] != slots[i-1]], [15, 30, 45])


if __name__ == "__main__":
    unittest.main()
