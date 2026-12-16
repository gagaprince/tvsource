# -*- coding: utf-8 -*-
import json
import os
import sqlite3
import sys
import tempfile
import unittest
import urllib.parse
from unittest import mock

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
        self.assertEqual(
            home["class"],
            [
                {"type_id": "rank_tv", "type_name": "剧集"},
                {"type_id": "rank_movie", "type_name": "电影"},
                {"type_id": "rank_total", "type_name": "热门"},
                {"type_id": "rank_variety", "type_name": "综艺"},
                {"type_id": "rank_cn_anime", "type_name": "国漫"},
                {"type_id": "rank_anime", "type_name": "动漫"},
                {"type_id": "rank_short", "type_name": "短剧"},
                {"type_id": "rank_personal", "type_name": "个人推荐"},
            ],
        )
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

    def test_douban_parse_rating_poster_and_metadata(self):
        raw = {
            "id": "35235320",
            "title": "测试剧集",
            "year": "2026",
            "pic": {"large": "https://img.example.com/large.jpg", "normal": "https://img.example.com/small.jpg"},
            "rating": {"value": 8.6},
            "card_subtitle": "2026 / 中国大陆 / 剧情 悬疑 / 导演 / 演员",
            "episodes_info": "26集全",
            "comment": "剧集简介",
        }
        item = rank_sources.normalize_douban_item(raw, 2)
        self.assertEqual(item["id"], "douban_35235320")
        self.assertEqual(item["year"], "2026")
        self.assertEqual(item["poster"], "https://img.example.com/large.jpg")
        self.assertIn("8.6分", item["remarks"])
        self.assertIn("26集全", item["remarks"])
        self.assertIn("剧情 悬疑", item["remarks"])
        self.assertEqual(item["country"], "中国大陆")
        self.assertEqual(item["description"], "剧集简介")

    def test_douban_recent_year_filter_and_rank(self):
        raw_items = []
        for index in range(12):
            raw_items.append({"id": str(index), "title": "新片{}".format(index), "year": "2026"})
        raw_items.append({"id": "old", "title": "老片", "year": "2010"})
        response = json.dumps({"subject_collection_items": raw_items}).encode("utf-8")
        with mock.patch.object(rank_sources.common, "http_get", return_value=(200, response, 1)):
            result = rank_sources.fetch_douban("rank_movie")
        self.assertEqual(len(result["items"]), 12)
        self.assertNotIn("老片", [item["title"] for item in result["items"]])
        self.assertEqual([item["rank"] for item in result["items"]], list(range(1, 13)))
        self.assertEqual(result["source"], "douban_movie_hot")

    def test_douban_movie_cover_url_field(self):
        item = rank_sources.normalize_douban_item(
            {"id": "1", "title": "测试电影", "year": "2026", "cover": {"url": "https://img9.doubanio.com/movie.jpg"}},
            1,
        )
        self.assertEqual(item["poster"], "https://img9.doubanio.com/movie.jpg")

    def test_cn_anime_puts_douban_chinese_titles_before_cms(self):
        douban_items = [
            {"id": "d1", "title": "豆瓣国漫", "country": "中国大陆", "remarks": "更新至1集"},
            {"id": "d2", "title": "日本动画", "country": "日本", "remarks": ""},
        ]
        cms_items = [
            {"id": "c{}".format(index), "title": "CMS国漫{}".format(index), "remarks": "更新"}
            for index in range(5)
        ]
        with mock.patch.object(rank_sources, "fetch_douban", return_value={"items": douban_items}), \
                mock.patch.object(rank_sources, "fetch_cn_anime_from_cms", return_value={"items": cms_items, "source": "cms_cn_anime"}):
            result = rank_sources.fetch_cn_anime()
        self.assertEqual(result["items"][0]["title"], "豆瓣国漫")
        self.assertNotIn("日本动画", [item["title"] for item in result["items"]])
        self.assertEqual(len(result["items"]), 6)
        self.assertEqual([item["rank"] for item in result["items"]], list(range(1, 7)))

    def test_douban_total_interleaves_movie_tv_and_other_categories(self):
        def items(prefix):
            return [{"id": "{}{}".format(prefix, index), "title": "{}{}".format(prefix, index)} for index in range(12)]

        streams = {
            "rank_movie": items("电影"),
            "rank_tv": items("剧集"),
            "rank_variety": items("综艺"),
            "rank_anime": items("动漫"),
        }
        merged = rank_sources.merge_douban_total(streams, limit=20)
        self.assertEqual([item["title"] for item in merged[:5]], ["电影0", "剧集0", "电影1", "剧集1", "综艺0"])
        self.assertEqual([item["rank"] for item in merged], list(range(1, 21)))

    def test_douban_failure_uses_360_with_warning(self):
        fallback = {"source": "360", "items": [{"id": "a", "title": "兜底片"}]}
        with mock.patch.object(rank_sources, "fetch_douban", side_effect=RuntimeError("HTTP 403")), \
                mock.patch.object(rank_sources, "fetch_360", return_value=fallback):
            result = rank_sources.fetch_rank("rank_movie")
        self.assertEqual(result["source"], "360")
        self.assertIn("HTTP 403", result["warning"])

    def test_parse_xml_vod_list(self):
        text = """<?xml version="1.0"?><rss><video><id>1</id><name><![CDATA[测试短剧]]></name><year>2026-01-01</year><pic>https://img.example.com/a.jpg</pic><note>更新至10集</note></video></rss>"""
        items = rank_sources.parse_vod_list(0, text)
        self.assertEqual(items[0]["name"], "测试短剧")
        normalized = rank_sources.normalize_cms_item(items[0], "cms", "测试站")
        self.assertEqual(normalized["title"], "测试短剧")
        self.assertEqual(normalized["year"], "2026")
        self.assertEqual(normalized["remarks"], "更新至10集")

    def test_rank_site_uses_native_collect_index(self):
        site = build_config.render_rank_site("https://tv.example.com/s-secret")
        self.assertEqual(site["api"], "https://tv.example.com/s-secret/rank/cms")
        self.assertEqual(site["indexs"], 1)
        self.assertEqual(site["searchable"], 0)

    def test_douban_poster_is_proxied_with_random_base_path(self):
        old_base = os.environ.get("TVSOURCE_BASE_URL")
        os.environ["TVSOURCE_BASE_URL"] = "https://tv.example.com/s-secret"
        try:
            poster = "https://img2.doubanio.com/view/poster.jpg"
            proxied = rank_store.poster_for_client(poster)
            self.assertTrue(proxied.startswith("https://tv.example.com/s-secret/rank/poster?url="))
            self.assertIn("img2.doubanio.com", urllib.parse.unquote(proxied))
            self.assertEqual(rank_store.poster_for_client("https://img.example.com/a.jpg"), "https://img.example.com/a.jpg")
            self.assertFalse(rank_store.is_douban_poster_url("https://doubanio.com.evil.example/a.jpg"))
        finally:
            if old_base is None:
                os.environ.pop("TVSOURCE_BASE_URL", None)
            else:
                os.environ["TVSOURCE_BASE_URL"] = old_base

    def test_fetch_poster_requires_douban_image_host(self):
        with self.assertRaises(ValueError):
            rank_web.fetch_poster("https://img.example.com/a.jpg")

    def test_fetch_poster_returns_image_response(self):
        headers = {"Content-Type": "image/jpeg"}
        response = (200, b"image-bytes", 1, headers)
        with mock.patch.object(rank_web.common, "http_request", return_value=response) as request:
            content_type, body = rank_web.fetch_poster("https://img2.doubanio.com/a.jpg")
        self.assertEqual(content_type, "image/jpeg")
        self.assertEqual(body, b"image-bytes")
        self.assertFalse(request.call_args.kwargs["allow_redirects"])


if __name__ == "__main__":
    unittest.main()
