# -*- coding: utf-8 -*-
import json
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

import build_config
import rank_sources
import rank_store
import rank_backup
import rank_web


class RankStoreTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = self.temp.name
        self.store = rank_store.RankStore(
            os.path.join(root, "rank.db"),
            os.path.join(root, "rank-state.json"),
            os.path.join(root, "rank.json"),
        )

    def tearDown(self):
        self.temp.cleanup()

    def add(self, title, **extra):
        data = {"title": title, "year": "2026", "remarks": "推荐", "enabled": True}
        data.update(extra)
        return self.store.add_recommendation(data)

    def test_recommendation_crud_order_and_publish(self):
        first = self.add("第一部")
        second = self.add("第二部")
        self.assertEqual([item["title"] for item in self.store._recommendation_rows()], ["第一部", "第二部"])
        self.store.reorder_recommendations([second["id"], first["id"]])
        payload = self.store.snapshot()
        self.assertEqual([item["vod_name"] for item in payload["categories"]["rank_personal"]], ["第二部", "第一部"])
        self.store.update_recommendation(first["id"], {"enabled": False, "title": "第一部改"})
        payload = self.store.snapshot()
        self.assertEqual([item["vod_name"] for item in payload["categories"]["rank_personal"]], ["第二部"])
        self.store.delete_recommendation(second["id"])
        self.assertEqual(self.store.snapshot()["categories"]["rank_personal"], [])
        logs = self.store.audit_logs()
        self.assertGreaterEqual(len(logs), 5)

    def test_duplicate_title_is_allowed_and_title_key_normalized(self):
        item = self.add("庆余年 第二季")
        self.assertEqual(item["title_key"], "庆余年第二季")
        duplicate = self.add("庆余年第二季")
        self.assertNotEqual(item["id"], duplicate["id"])

    def test_cms_categories_home_and_pagination(self):
        for index in range(35):
            self.add("影片{}".format(index))
        home = self.store.cms_payload("rank_personal", 1)
        self.assertEqual([item["type_id"] for item in home["class"]], rank_store.CATEGORY_IDS)
        self.assertEqual(len(home["list"]), 30)
        self.assertEqual(home["total"], 35)
        personal = self.store.cms_payload("rank_personal", 2)
        self.assertEqual(len(personal["list"]), 5)
        self.assertEqual(personal["pagecount"], 2)
        unknown = self.store.cms_payload("not-exists", 1)
        self.assertEqual(unknown["list"], [])

    def test_failed_update_preserves_previous_items(self):
        item = {"id": "a", "title": "热门片", "rank": 1, "poster": "", "remarks": "9分"}
        self.store.merge_automatic({"rank_total": {"source": "360", "items": [item]}})
        before = self.store.snapshot()["categories"]["rank_total"]
        self.store.merge_automatic({"rank_total": {"items": [], "error": "HTTP 500"}})
        after = self.store.snapshot()["categories"]["rank_total"]
        self.assertEqual(before, after)
        status = self.store.health()["categories"]["rank_total"]
        self.assertEqual(status["consecutive_failures"], 1)
        self.assertEqual(status["item_count"], 1)

    def test_password_hash_and_session_signature(self):
        encoded = rank_store.hash_password("a-secure-password")
        self.assertTrue(rank_store.verify_password("a-secure-password", encoded))
        self.assertFalse(rank_store.verify_password("wrong", encoded))
        old_secret = os.environ.get("TVSOURCE_ADMIN_SESSION_SECRET")
        os.environ["TVSOURCE_ADMIN_SESSION_SECRET"] = "test-secret"
        try:
            token = rank_web.create_session()
            self.assertTrue(rank_web.valid_session(token))
            self.assertFalse(rank_web.valid_session(token + "x"))
            csrf = rank_web.csrf_for_session(token)
            self.assertEqual(csrf, rank_web.csrf_for_session(token))
        finally:
            if old_secret is None:
                os.environ.pop("TVSOURCE_ADMIN_SESSION_SECRET", None)
            else:
                os.environ["TVSOURCE_ADMIN_SESSION_SECRET"] = old_secret

    def test_sqlite_backup_can_be_opened(self):
        self.add("需要备份的推荐")
        backup_path = rank_backup.create_backup(
            self.store.db_path, os.path.join(self.temp.name, "backups"), keep=2
        )
        connection = sqlite3.connect(backup_path)
        try:
            count = connection.execute("SELECT COUNT(*) FROM recommendations").fetchone()[0]
        finally:
            connection.close()
        self.assertEqual(count, 1)


class RankSourceTest(unittest.TestCase):
    def test_360_parse_and_cover_cleanup(self):
        raw = {
            "title": "测试影片",
            "pubdate": "2026-01-02",
            "pv": "45,080",
            "doubanscore": "8.8",
            "cover": "https://img.example.com/a.",
            "description": "简介",
            "ent_id": "abc",
            "cat": 1,
        }
        item = rank_sources.normalize_360_item(raw, 1)
        self.assertEqual(item["poster"], "https://img.example.com/a")
        self.assertEqual(item["year"], "2026")
        self.assertIn("4.5万热度", item["remarks"])
        self.assertIn("8.8分", item["remarks"])

    def test_cover_rejects_javascript_scheme(self):
        self.assertEqual(rank_sources.normalize_cover("javascript:alert(1)"), "")

    def test_parse_xml_vod_list(self):
        text = """<?xml version="1.0"?><rss><video><id>1</id><name><![CDATA[测试短剧]]></name><pic>https://img.example.com/a.jpg</pic><note>更新至10集</note></video></rss>"""
        items = rank_sources.parse_vod_list(0, text)
        self.assertEqual(items[0]["name"], "测试短剧")
        normalized = rank_sources.normalize_cms_item(items[0], "cms", "测试站")
        self.assertEqual(normalized["title"], "测试短剧")
        self.assertEqual(normalized["remarks"], "更新至10集")

    def test_rank_site_uses_native_collect_index(self):
        site = build_config.render_rank_site("https://tv.example.com/s-secret")
        self.assertEqual(site["api"], "https://tv.example.com/s-secret/rank/cms")
        self.assertEqual(site["indexs"], 1)
        self.assertEqual(site["searchable"], 0)


if __name__ == "__main__":
    unittest.main()
