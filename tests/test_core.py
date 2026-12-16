# -*- coding: utf-8 -*-
import json
import os
import socket
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

import common
import probe_vod
import build_config
import audit_categories
import pan_adapter


class TestSSRF(unittest.TestCase):
    def test_private_addresses_rejected(self):
        for ip in ("10.0.0.1", "172.16.5.4", "192.168.1.1", "127.0.0.1", "169.254.169.254", "::1", "fc00::1"):
            self.assertFalse(common.is_public_ip(ip), ip)

    def test_public_addresses_allowed(self):
        for ip in (
            "8.8.8.8",
            "223.5.5.5",
            "2606:4700:4700::1111",
            "2001::c73b:94de",  # NAT64/Teredo 合成地址，仍属全球单播
            "::ffff:8.8.8.8",  # IPv4-mapped IPv6
        ):
            self.assertTrue(common.is_public_ip(ip), ip)

    def test_assert_public_url_blocks_internal(self):
        fake = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]
        with mock.patch("socket.getaddrinfo", return_value=fake):
            with self.assertRaises(common.SSRFError):
                common.assert_public_url("http://internal.example.com/a")

    def test_assert_public_url_rejects_bad_scheme(self):
        with self.assertRaises(common.SSRFError):
            common.assert_public_url("file:///etc/passwd")

    def test_doh_getaddrinfo_synthesis(self):
        with mock.patch.object(common, "_doh_lookup", return_value=["116.89.243.8"]):
            infos = common._doh_getaddrinfo("suoniapi.com", 443)
        self.assertEqual(infos[0][4][0], "116.89.243.8")

    def test_doh_endpoint_uses_system_resolver(self):
        fake = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("223.5.5.5", 0))]
        with mock.patch.object(common, "DOH_HOST", "dns.alidns.com"), \
             mock.patch.object(common, "_original_getaddrinfo", return_value=fake) as original, \
             mock.patch.object(common, "_doh_lookup") as lookup:
            infos = common._doh_getaddrinfo("dns.alidns.com", 443)
        self.assertEqual(infos, fake)
        original.assert_called_once()
        lookup.assert_not_called()

        literal = common._doh_getaddrinfo("8.8.8.8", 443)
        self.assertEqual(literal[0][4][0], "8.8.8.8")


class TestLenientJson(unittest.TestCase):
    def test_bom_and_comments(self):
        text = "﻿// 免责声明\n{\"a\": 1} // 尾部注释"
        self.assertEqual(common.parse_lenient_json(text), {"a": 1})

    def test_concatenated_json_takes_first(self):
        self.assertEqual(common.parse_lenient_json('{"a": 1}{"b": 2}'), {"a": 1})

    def test_xml_detection(self):
        self.assertTrue(common.looks_like_xml("  <?xml version='1.0'?>"))
        self.assertFalse(common.looks_like_xml('{"a": 1}'))


class TestScoring(unittest.TestCase):
    def test_latency_boundaries(self):
        full = probe_vod.score_site(300, 1.0, 15, 20, 0.3, True)
        self.assertEqual(full, 100.0)
        slow = probe_vod.score_site(5000, 1.0, 15, 20, 0.3, True)
        self.assertEqual(slow, 60.0)

    def test_quality_and_search_weight(self):
        score = probe_vod.score_site(300, 1.0, 15, 20, 0.0, False)
        self.assertEqual(score, 85.0)

    def test_quality_ratio(self):
        titles = ["4K 大片", "普通剧", "蓝光电影", "综艺"]
        self.assertEqual(probe_vod.quality_ratio(titles), 0.5)

    def test_search_judgement(self):
        home = [("1", "首页最新片")]
        ok, hits = probe_vod.judge_search([("2", "庆余年第一季")], [], home)
        self.assertEqual((ok, hits), ("ok", 1))
        empty, _ = probe_vod.judge_search([], [], home)
        self.assertEqual(empty, "empty")
        ignored, _ = probe_vod.judge_search(home, home, home)
        self.assertEqual(ignored, "ignored")
        irrelevant, _ = probe_vod.judge_search([("3", "万古神帝")], [], home)
        self.assertEqual(irrelevant, "irrelevant")


class TestStatusMerge(unittest.TestCase):
    def _probe(self, alive, latency=300):
        return {
            "key": "k",
            "at": "2026-12-15T20:00:00+08:00",
            "alive": alive,
            "latency_ms": latency if alive else None,
            "categories": 20 if alive else 0,
            "sample_count": 20 if alive else 0,
            "ratio_4k": 0.3 if alive else 0.0,
            "search_ok": True,
            "last_search_at": "2026-12-15",
            "error": "" if alive else "boom",
        }

    def test_three_failures_mark_down(self):
        previous = {
            "alive": True,
            "fail_streak": 0,
            "ok_streak": 1,
            "history": [{"at": "2026-12-15T19:00:00+08:00", "alive": True, "latency_ms": 300}],
        }
        for _ in range(2):
            previous = probe_vod.merge_status(previous, self._probe(False))
            self.assertTrue(previous["alive"])
        previous = probe_vod.merge_status(previous, self._probe(False))
        self.assertFalse(previous["alive"])
        self.assertEqual(previous["fail_streak"], 3)

    def test_two_successes_recover(self):
        down = {
            "alive": False,
            "fail_streak": 3,
            "ok_streak": 0,
            "history": [{"at": "2026-12-15T19:00:00+08:00", "alive": False, "latency_ms": None}],
        }
        first = probe_vod.merge_status(down, self._probe(True))
        self.assertFalse(first["alive"])
        second = probe_vod.merge_status(first, self._probe(True))
        self.assertTrue(second["alive"])
        self.assertEqual(second["fail_streak"], 0)

    def test_first_probe_success_goes_live(self):
        first = probe_vod.merge_status({}, self._probe(True))
        self.assertTrue(first["alive"])
        self.assertEqual(first["fail_streak"], 0)

    def test_single_failure_then_success_recovers_immediately(self):
        failed = probe_vod.merge_status({}, self._probe(False))
        self.assertFalse(failed["alive"])
        self.assertEqual(failed["fail_streak"], 1)
        recovered = probe_vod.merge_status(failed, self._probe(True))
        self.assertTrue(recovered["alive"])
        self.assertEqual(recovered["fail_streak"], 0)

    def test_history_capped(self):
        previous = {}
        for _ in range(35):
            previous = probe_vod.merge_status(previous, self._probe(True))
        self.assertEqual(len(previous["history"]), probe_vod.HISTORY_KEEP)


class TestBuildSelection(unittest.TestCase):
    def test_gate_and_pinned(self):
        candidates = [
            {"key": "good", "name": "达标站", "type": 1, "api": "https://a/vod", "pinned": False},
            {"key": "slow", "name": "低分站", "type": 1, "api": "https://b/vod", "pinned": False},
            {"key": "pin", "name": "保底站", "type": 1, "api": "https://c/vod", "pinned": True},
            {"key": "dead", "name": "死站", "type": 1, "api": "https://d/vod", "pinned": False},
        ]
        status = {
            "good": {"alive": True, "fail_streak": 0, "score": 90.0, "latency_ms_p50": 300, "search_ok": True},
            "slow": {"alive": True, "fail_streak": 0, "score": 40.0, "latency_ms_p50": 3000},
            "pin": {"alive": True, "fail_streak": 0, "score": 10.0, "latency_ms_p50": 4000},
            "dead": {"alive": False, "fail_streak": 3, "score": 0.0, "latency_ms_p50": None},
        }
        records = build_config.select_sites(candidates, status)
        keys = [item["key"] for item, _ in records]
        self.assertEqual(keys, ["good", "pin"])
        config = build_config.render(records)
        self.assertEqual(config["spider"], "")
        self.assertEqual(config["sites"][0]["key"], "good")
        self.assertEqual(config["sites"][0]["searchable"], 1)
        self.assertEqual(config["sites"][1]["searchable"], 0)

    def test_brand_dedup_keeps_best(self):
        candidates = [
            {"key": "ff_a", "name": "非凡资源", "type": 1, "api": "https://a/vod", "pinned": False},
            {"key": "ff_b", "name": "非凡资源", "type": 1, "api": "https://b/vod", "pinned": False},
            {"key": "ty", "name": "天涯资源", "type": 1, "api": "https://c/vod", "pinned": False},
        ]
        status = {
            "ff_a": {"alive": True, "fail_streak": 0, "score": 80.0, "latency_ms_p50": 500},
            "ff_b": {"alive": True, "fail_streak": 0, "score": 90.0, "latency_ms_p50": 300},
            "ty": {"alive": True, "fail_streak": 0, "score": 70.0, "latency_ms_p50": 800},
        }
        records = build_config.select_sites(candidates, status)
        keys = [item["key"] for item, _ in records]
        self.assertEqual(keys, ["ff_b", "ty"])

    def test_category_whitelist_uses_names(self):
        state = {
            "alive": True,
            "fail_streak": 0,
            "score": 90.0,
            "latency_ms_p50": 300,
            "search_ok": True,
            "category_audit": {
                "complete": True,
                "categories": [
                    {"name": "动作片", "eligible": True},
                    {"name": "电影", "eligible": False},
                    {"name": "国产剧", "eligible": True},
                ],
            },
        }
        records = build_config.select_sites(
            [{"key": "good", "name": "达标站", "type": 1, "api": "https://a/vod"}],
            {"good": state},
        )
        site = build_config.render(records)["sites"][0]
        self.assertEqual(site["categories"], ["动作片", "国产剧"])

    def test_complete_empty_audit_excludes_site(self):
        state = {
            "alive": True,
            "fail_streak": 0,
            "score": 90.0,
            "latency_ms_p50": 300,
            "category_audit": {"complete": True, "categories": []},
        }
        records = build_config.select_sites(
            [{"key": "empty", "name": "空壳站", "type": 1, "api": "https://a/vod"}],
            {"empty": state},
        )
        self.assertEqual(records, [])

    def test_incomplete_audit_does_not_filter_categories(self):
        state = {
            "alive": True,
            "fail_streak": 0,
            "score": 90.0,
            "latency_ms_p50": 300,
            "category_audit": {"complete": False, "categories": []},
        }
        records = build_config.select_sites(
            [{"key": "good", "name": "达标站", "type": 1, "api": "https://a/vod"}],
            {"good": state},
        )
        self.assertEqual(len(records), 1)
        self.assertNotIn("categories", build_config.render(records)["sites"][0])

    def test_pan_site_absolute_api(self):
        sites = build_config.render_pan_sites(
            [{"key": "pan", "name": "网盘", "path": "/pan/sopan", "timeout": 20}],
            "http://192.168.1.23:8931/",
        )
        self.assertEqual(sites[0]["api"], "http://192.168.1.23:8931/pan/sopan")
        self.assertEqual(sites[0]["type"], 1)
        self.assertEqual(sites[0]["searchable"], 1)
        self.assertNotIn("categories", sites[0])

    def test_quark_spider_site_has_local_endpoints_and_jar(self):
        sites = build_config.render_pan_sites(
            [{
                "key": "quark",
                "name": "夸克",
                "mode": "spider",
                "jar": "/jar/tvsource-pan-v1.jar",
                "search_path": "/pan/sopan?drive=quark",
            }],
            "http://192.168.1.23:8931",
        )
        site = sites[0]
        self.assertEqual(site["type"], 3)
        self.assertEqual(site["api"], "csp_TvSourcePan")
        self.assertEqual(site["jar"], "http://192.168.1.23:8931/jar/tvsource-pan-v1.jar")
        ext = json.loads(site["ext"])
        self.assertEqual(ext["search"], "http://192.168.1.23:8931/pan/sopan?drive=quark")
        self.assertEqual(ext["resolve"], "http://192.168.1.23:8931/api/pan/resolve")

    def test_disabled_pan_key_environment(self):
        sources = [
            {"key": "wogg", "name": "玩偶", "mode": "spider", "jar": "/a.jar"},
            {"key": "quark", "name": "夸克", "mode": "spider", "jar": "/a.jar"},
        ]
        with mock.patch.dict(os.environ, {"TVSOURCE_DISABLED_PAN_KEYS": "wogg"}):
            sites = build_config.render_pan_sites(sources, "https://example.com/s-x")
        self.assertEqual([site["key"] for site in sites], ["quark"])

    def test_static_assets_sync_to_separate_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = os.path.join(temporary, "source")
            destination = os.path.join(temporary, "destination")
            os.makedirs(os.path.join(source, "jar"))
            with open(os.path.join(source, "landing.html"), "w", encoding="utf-8") as handle:
                handle.write("landing")
            with open(os.path.join(source, "jar", "pan.jar"), "wb") as handle:
                handle.write(b"jar")
            build_config.sync_static_assets(destination, source)
            with open(os.path.join(destination, "landing.html"), encoding="utf-8") as handle:
                self.assertEqual(handle.read(), "landing")
            with open(os.path.join(destination, "jar", "pan.jar"), "rb") as handle:
                self.assertEqual(handle.read(), b"jar")


class TestCategoryAudit(unittest.TestCase):
    def test_parse_json_categories(self):
        text = json.dumps({"class": [{"type_id": 6, "type_name": "动作片"}]})
        self.assertEqual(
            audit_categories.parse_categories(1, text),
            [{"id": "6", "name": "动作片"}],
        )

    def test_parse_xml_categories(self):
        text = '<rss><class><ty id="6">动作片</ty><ty id="7"><![CDATA[喜剧片]]></ty></class></rss>'
        self.assertEqual(
            audit_categories.parse_categories(0, text),
            [{"id": "6", "name": "动作片"}, {"id": "7", "name": "喜剧片"}],
        )

    def test_parse_category_page_total(self):
        text = json.dumps({"total": "5160", "pagecount": "258", "list": [{"vod_id": 1}]})
        self.assertEqual(audit_categories.parse_category_page(1, text), (1, 5160, 258))
        xml = '<rss><list recordcount="20" pagecount="1"><video><id>1</id></video></list></rss>'
        self.assertEqual(audit_categories.parse_category_page(0, xml), (1, 20, 1))

    def test_blocked_and_low_content(self):
        self.assertTrue(audit_categories.blocked_category("伦理片"))
        self.assertTrue(audit_categories.blocked_category("擦边短剧"))
        self.assertTrue(audit_categories.blocked_category("购物频道"))
        self.assertFalse(audit_categories.blocked_category("动作片"))
        candidate = {"type": 1, "api": "https://a/vod"}
        response = (200, json.dumps({"total": 2, "list": [{"vod_id": 1}]}).encode(), 100)
        with mock.patch.object(audit_categories.common, "http_get", return_value=response):
            result = audit_categories.audit_category(candidate, {"id": "1", "name": "电影"}, 20)
        self.assertFalse(result["eligible"])
        self.assertEqual(result["total"], 2)


class TestPanAdapter(unittest.TestCase):
    def setUp(self):
        self.data_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.data_dir.cleanup)
        pan_adapter.link_health = pan_adapter.LinkHealth(
            os.path.join(self.data_dir.name, "pan_link_health.json")
        )
        pan_adapter.search_cache = pan_adapter.TTLCache()
        pan_adapter.resolve_cache = pan_adapter.TTLCache()
        pan_adapter.wogg_adapter.search_cache = pan_adapter.wogg_adapter.TTLCache()
        pan_adapter.wogg_adapter.detail_cache = pan_adapter.wogg_adapter.TTLCache()
        pan_adapter.wogg_adapter.share_check_cache = pan_adapter.wogg_adapter.TTLCache()
        pan_adapter.poster_matcher.clear_cache()
        poster_patcher = mock.patch.object(
            pan_adapter.poster_matcher, "get_candidates", return_value=[]
        )
        poster_patcher.start()
        self.addCleanup(poster_patcher.stop)

    def test_vod_id_roundtrip(self):
        encoded = pan_adapter.encode_vod_id(216365, "quark", "abc", "庆余年")
        self.assertEqual(
            pan_adapter.decode_vod_id(encoded),
            (216365, "quark", "abc", "庆余年"),
        )
        wogg = pan_adapter.encode_vod_id(76340, "quark", "", "庆余年", "wogg")
        self.assertEqual(
            pan_adapter.decode_vod_record(wogg),
            (76340, "quark", "", "庆余年", "wogg"),
        )

    def test_title_relevance(self):
        self.assertTrue(pan_adapter.title_matches("庆余年", "庆余年 第一季 4K"))
        self.assertTrue(pan_adapter.title_matches("庆余年 第二季", "庆余年第二季 2024"))
        self.assertFalse(pan_adapter.title_matches("庆余年", "万古神帝"))

    def test_search_filters_and_encodes_ids(self):
        payload = {
            "page": 1,
            "total_pages": 1,
            "page_size": 20,
            "total": 3,
            "items": [
                {"link_id": 1, "title": "庆余年 4K", "drive_type": "quark", "link_valid": True},
                {"link_id": 2, "title": "无关电影", "drive_type": "quark", "link_valid": True},
                {"link_id": 3, "title": "庆余年.txt", "drive_type": "baidu", "link_valid": True},
            ],
        }
        response = (200, json.dumps(payload).encode(), 100)
        with mock.patch.object(pan_adapter.common, "http_get", return_value=response):
            result = pan_adapter.search("庆余年", 1, "http://127.0.0.1:8931")
        self.assertEqual(len(result["list"]), 1)
        self.assertEqual(result["list"][0]["vod_name"], "庆余年 4K")
        self.assertTrue(result["list"][0]["vod_pic"].endswith("/pan-icon.png"))

    def test_detail_returns_push_url_with_passcode(self):
        encoded = pan_adapter.encode_vod_id(1, "quark", "abcd", "庆余年")
        with mock.patch.object(
            pan_adapter,
            "resolve_share",
            return_value="https://pan.quark.cn/s/abc?pwd=abcd",
        ):
            result = pan_adapter.detail(encoded, "http://127.0.0.1:8931")
        vod = result["list"][0]
        self.assertEqual(vod["vod_play_from"], "夸克网盘")
        self.assertIn("push://https://pan.quark.cn/s/abc?pwd=abcd", vod["vod_play_url"])

    def test_share_host_validation(self):
        url = "https://pan.quark.cn/s/abc"
        self.assertEqual(pan_adapter.validate_share_url(url, "quark"), url)
        with self.assertRaises(pan_adapter.UpstreamError):
            pan_adapter.validate_share_url("https://evil.example/s/abc", "quark")
        self.assertEqual(
            pan_adapter.with_passcode(url, "abcd"),
            "https://pan.quark.cn/s/abc?pwd=abcd",
        )

    def test_search_can_limit_to_quark(self):
        payload = {
            "page": 1,
            "total_pages": 1,
            "page_size": 20,
            "total": 2,
            "items": [
                {"link_id": 1, "title": "庆余年", "drive_type": "quark", "link_valid": True},
                {"link_id": 2, "title": "庆余年", "drive_type": "baidu", "link_valid": True},
            ],
        }
        response = (200, json.dumps(payload).encode(), 100)
        with mock.patch.object(pan_adapter.common, "http_get", return_value=response):
            result = pan_adapter.search("庆余年", 1, "http://127.0.0.1:8931", "quark")
        self.assertEqual([item["vod_id"] and pan_adapter.decode_vod_id(item["vod_id"])[1] for item in result["list"]], ["quark"])

    def test_resolve_by_id_returns_share_metadata(self):
        encoded = pan_adapter.encode_vod_id(9, "quark", "abcd", "庆余年")
        with mock.patch.object(
            pan_adapter,
            "resolve_share",
            return_value="https://pan.quark.cn/s/abc?pwd=abcd",
        ):
            result = pan_adapter.resolve_by_id(encoded)
        self.assertEqual(result["drive"], "quark")
        self.assertEqual(result["title"], "庆余年")
        self.assertIn("pan.quark.cn/s/abc", result["url"])

    def test_invalid_share_is_cached_and_filtered_from_search(self):
        encoded = pan_adapter.encode_vod_id(262850, "quark", "", "庆余年")
        response = (400, json.dumps({"detail": "链接无效"}).encode(), 100, {})
        with mock.patch.object(pan_adapter.common, "http_request", return_value=response):
            with self.assertRaises(pan_adapter.InvalidShareError):
                pan_adapter.resolve_by_id(encoded)

        self.assertTrue(pan_adapter.link_health.is_invalid(262850, "quark", ""))
        restored = pan_adapter.LinkHealth(pan_adapter.link_health.path)
        self.assertTrue(restored.is_invalid(262850, "quark", ""))

        payload = {
            "page": 1,
            "total_pages": 1,
            "page_size": 20,
            "total": 1,
            "items": [
                {"link_id": 262850, "title": "庆余年", "drive_type": "quark", "link_valid": True},
            ],
        }
        search_response = (200, json.dumps(payload).encode(), 100)
        with mock.patch.object(pan_adapter.common, "http_get", return_value=search_response):
            result = pan_adapter.search("庆余年", 1, "http://127.0.0.1:8931", "quark")
        self.assertEqual(result["list"], [])

    def test_temporary_resolve_failure_is_not_blacklisted(self):
        encoded = pan_adapter.encode_vod_id(262851, "quark", "", "庆余年")
        response = (502, json.dumps({"detail": "timeout"}).encode(), 100, {})
        with mock.patch.object(pan_adapter.common, "http_request", return_value=response):
            with self.assertRaises(pan_adapter.UpstreamError):
                pan_adapter.resolve_by_id(encoded)
        self.assertFalse(pan_adapter.link_health.is_invalid(262851, "quark", ""))

    def test_invalid_share_auto_switches_to_next_candidate(self):
        original = pan_adapter.encode_vod_id(1, "quark", "", "庆余年")
        fallback = pan_adapter.encode_vod_id(2, "quark", "", "庆余年 4K")
        search_result = {"list": [{"vod_id": fallback}]}

        def fake_resolve(link_id, drive, passcode):
            if link_id == 1:
                raise pan_adapter.InvalidShareError("链接无效")
            return "https://pan.quark.cn/s/valid"

        with mock.patch.object(pan_adapter, "resolve_share", side_effect=fake_resolve), \
             mock.patch.object(pan_adapter, "search", return_value=search_result):
            result = pan_adapter.resolve_by_id(original, True, "http://127.0.0.1:8931")
        self.assertEqual(result["id"], fallback)
        self.assertEqual(result["title"], "庆余年 4K")
        self.assertEqual(result["url"], "https://pan.quark.cn/s/valid")

    def test_wogg_search_preserves_artwork_and_source(self):
        payload = {
            "page": 1,
            "pagecount": 1,
            "items": [
                {
                    "detail_id": 76340,
                    "title": "庆余年 第一季",
                    "poster": "https://img.example.com/qyn.jpg",
                    "year": "2019",
                    "status": "完结",
                }
            ],
        }
        with mock.patch.object(pan_adapter.wogg_adapter, "search", return_value=payload):
            result = pan_adapter.search_wogg("庆余年", 1, "http://127.0.0.1:8931", "quark")
        item = result["list"][0]
        self.assertEqual(item["vod_pic"], "https://img.example.com/qyn.jpg")
        self.assertEqual(
            pan_adapter.decode_vod_record(item["vod_id"]),
            (76340, "quark", "", "庆余年 第一季", "wogg"),
        )

    def test_wogg_resolution_uses_detail_adapter(self):
        encoded = pan_adapter.encode_vod_id(76340, "quark", "", "庆余年", "wogg")
        with mock.patch.object(
            pan_adapter.wogg_adapter,
            "resolve_share",
            return_value={"url": "https://pan.quark.cn/s/abc", "passcode": "abcd"},
        ) as resolve:
            result = pan_adapter.resolve_by_id(encoded)
        resolve.assert_called_once_with(76340)
        self.assertEqual(result["url"], "https://pan.quark.cn/s/abc?pwd=abcd")

    def test_wogg_invalid_health_is_isolated_from_sopan(self):
        pan_adapter.link_health.mark_invalid(
            76340, "quark", "", "all invalid", source="wogg"
        )
        self.assertTrue(
            pan_adapter.link_health.is_invalid(76340, "quark", "", source="wogg")
        )
        self.assertFalse(pan_adapter.link_health.is_invalid(76340, "quark", ""))


class TestPosterMatcher(unittest.TestCase):
    def setUp(self):
        pan_adapter.poster_matcher.clear_cache()
        self.candidates = [
            {
                "name": "庆余年 第二季",
                "year": "2024",
                "poster": "https://img.example.com/s2.jpg",
            },
            {
                "name": "庆余年之风起沧州",
                "year": "2024",
                "poster": "https://img.example.com/spinoff.jpg",
            },
            {
                "name": "庆余年 第一季",
                "year": "2019",
                "poster": "https://img.example.com/s1.jpg",
            },
        ]

    def match(self, title):
        return pan_adapter.poster_matcher.match_poster(title, "庆余年", self.candidates)

    def test_season_and_year_select_matching_poster(self):
        self.assertEqual(self.match("庆余年 第二季 (2024)"), "https://img.example.com/s2.jpg")
        self.assertEqual(
            self.match("庆余年(2019)全46集 4K"), "https://img.example.com/s1.jpg"
        )

    def test_plain_title_defaults_to_first_season(self):
        self.assertEqual(self.match("庆余年 4K"), "https://img.example.com/s1.jpg")

    def test_spinoff_does_not_use_main_series_poster(self):
        self.assertEqual(
            self.match("庆余年之风起沧州"), "https://img.example.com/spinoff.jpg"
        )
        self.assertIsNone(self.match("庆余年之帝王业"))

    def test_year_conflict_rejects_match(self):
        self.assertIsNone(self.match("庆余年 第二季 (2019)"))

    def test_provider_failure_keeps_png_fallback(self):
        videos = [{"vod_name": "庆余年", "vod_pic": ""}]
        fallback = "http://127.0.0.1:8931/pan-icon.png"
        with mock.patch.object(
            pan_adapter.poster_matcher,
            "get_candidates",
            side_effect=RuntimeError("timeout"),
        ):
            pan_adapter.poster_matcher.apply_posters(videos, "庆余年", fallback)
        self.assertEqual(videos[0]["vod_pic"], fallback)


class TestWoggParser(unittest.TestCase):
    def test_search_items_include_poster_and_detail_id(self):
        html = """
        <div class="module-search-item"><div class="module-item-pic">
          <img data-src="https://img.example.com/a&amp;b=1" alt="庆余年 第一季">
        </div><div class="video-info-header">
          <a class="video-serial" href="/voddetail/76340.html" title="庆余年 第一季">完结</a>
          <h3><a href="/voddetail/76340.html" title="庆余年 第一季">庆余年 第一季</a></h3>
          <a href="/vodsearch/-------------2019.html">2019</a>
        </div></div>
        """
        items = pan_adapter.wogg_adapter.parse_search(html)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["detail_id"], 76340)
        self.assertEqual(items[0]["title"], "庆余年 第一季")
        self.assertEqual(items[0]["year"], "2019")
        self.assertEqual(items[0]["status"], "完结")
        self.assertEqual(items[0]["poster"], "https://img.example.com/a&b=1")

    def test_detail_extracts_quark_links_and_passcode(self):
        html = """
        <div class="module-row-one"><a class="module-row-text copy"
          data-clipboard-text="https://pan.quark.cn/s/abc?pwd=abcd">庆余年</a></div>
        <div class="module-row-one"><a class="module-row-text copy"
          href="https://pan.quark.cn/s/def">提取码：wxyz</a></div>
        """
        links = pan_adapter.wogg_adapter.parse_detail(html)
        self.assertEqual(
            links,
            [
                {"url": "https://pan.quark.cn/s/abc", "passcode": "abcd"},
                {"url": "https://pan.quark.cn/s/def", "passcode": "wxyz"},
            ],
        )

    def test_resolution_skips_explicitly_invalid_share(self):
        links = [
            {"url": "https://pan.quark.cn/s/bad", "passcode": ""},
            {"url": "https://pan.quark.cn/s/good", "passcode": ""},
        ]
        with mock.patch.object(pan_adapter.wogg_adapter, "get_links", return_value=links), \
             mock.patch.object(pan_adapter.wogg_adapter, "check_share", side_effect=[False, True]):
            selected = pan_adapter.wogg_adapter.resolve_share(1)
        self.assertEqual(selected["url"], "https://pan.quark.cn/s/good")

    def test_resolution_returns_unverified_share_on_unknown_state(self):
        links = [{"url": "https://pan.quark.cn/s/unknown", "passcode": ""}]
        with mock.patch.object(pan_adapter.wogg_adapter, "get_links", return_value=links), \
             mock.patch.object(pan_adapter.wogg_adapter, "check_share", return_value=None):
            selected = pan_adapter.wogg_adapter.resolve_share(1)
        self.assertEqual(selected["url"], "https://pan.quark.cn/s/unknown")


if __name__ == "__main__":
    unittest.main()
