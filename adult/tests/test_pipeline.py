# -*- coding: utf-8 -*-

import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import unittest
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import build
import beer
import crd91
import cms
import hub51
import huangtao
import policy
import serve


class ParserTests(unittest.TestCase):
    def test_json_categories_and_listing(self):
        text = """
        {"class":[{"type_id":1,"type_name":"亚洲情色"}],
         "total":25,"pagecount":2,"list":[{"vod_id":1,"vod_play_url":"a$b"}]}
        """
        categories = cms.parse_categories(1, text)
        self.assertEqual(categories, [{"id": "1", "name": "亚洲情色"}])
        listing = cms.parse_listing(1, text)
        self.assertEqual(listing["item_count"], 1)
        self.assertEqual(listing["total"], 25)
        self.assertEqual(listing["play_fields"], 1)

    def test_xml_categories_and_listing(self):
        text = """<?xml version="1.0"?>
        <xml><class><ty id="1"><![CDATA[亚洲情色]]></ty></class>
        <list recordcount="30" pagecount="2"><video><dl><dd>play</dd></dl></video></list></xml>
        """
        categories = cms.parse_categories(0, text)
        self.assertEqual(categories, [{"id": "1", "name": "亚洲情色"}])
        listing = cms.parse_listing(0, text)
        self.assertEqual(listing["item_count"], 1)
        self.assertEqual(listing["total"], 30)
        self.assertEqual(listing["play_fields"], 1)


class BuildTests(unittest.TestCase):
    def setUp(self):
        self.today = dt.date.today().isoformat()
        self.candidate = {
            "key": "a18_test",
            "name": "Test",
            "brand": "test",
            "type": 1,
            "api": "https://example.com/api.php/provide/vod/",
            "enabled": True,
        }
        self.signature = "signature"
        self.policy = {
            "version": 1,
            "sites": {
                "a18_test": {
                    "access_mode": "browse_locked",
                    "review_status": "local_preview",
                    "reviewed_at": None,
                    "categories": {"1": "亚洲情色"},
                }
            },
        }
        self.status = {
            "sites": {
                "a18_test": {
                    "alive": True,
                    "fail_streak": 0,
                    "score": 90,
                    "latency_ms": 300,
                    "search_ok": True,
                    "category_signature": self.signature,
                    "category_audit": {
                        "complete": True,
                        "audited_at": self.today,
                        "category_signature": self.signature,
                        "categories": [{
                            "id": "1",
                            "name": "亚洲情色",
                            "ok": True,
                        }],
                    },
                }
            }
        }

    def select(self, local_preview=True):
        return build.select_sites(
            [self.candidate], self.status, self.policy, local_preview
        )

    def test_local_preview_renders_locked_cms_site(self):
        records, rejected = self.select()
        self.assertEqual(rejected, {})
        document = build.render(records, local_preview=True)
        site = document["sites"][0]
        self.assertEqual(site["key"], "a18_test")
        self.assertEqual(site["categories"], ["亚洲情色"])
        self.assertEqual(site["searchable"], 0)
        self.assertEqual(site["quickSearch"], 0)
        self.assertEqual(document["spider"], "")
        self.assertNotIn("jar", document)

    def test_production_requires_manual_review(self):
        records, rejected = self.select(local_preview=False)
        self.assertEqual(records, [])
        self.assertIn("not manually reviewed", rejected["a18_test"])

    def test_production_accepts_current_review(self):
        site_policy = self.policy["sites"]["a18_test"]
        site_policy["review_status"] = "reviewed"
        site_policy["reviewed_at"] = self.today
        records, rejected = self.select(local_preview=False)
        self.assertEqual(rejected, {})
        self.assertEqual(len(records), 1)

    def test_stale_review_is_rejected(self):
        site_policy = self.policy["sites"]["a18_test"]
        site_policy["review_status"] = "reviewed"
        site_policy["reviewed_at"] = "2020-01-01"
        records, rejected = self.select(local_preview=False)
        self.assertEqual(records, [])
        self.assertIn("older than 90 days", rejected["a18_test"])

    def test_signature_change_invalidates_audit(self):
        self.status["sites"]["a18_test"]["category_signature"] = "changed"
        records, rejected = self.select()
        self.assertEqual(records, [])
        self.assertIn("differs from probe", rejected["a18_test"])

    def test_failed_category_check_excludes_site(self):
        audit = self.status["sites"]["a18_test"]["category_audit"]
        audit["complete"] = False
        audit["categories"][0]["ok"] = False
        records, rejected = self.select()
        self.assertEqual(records, [])
        self.assertIn("audit incomplete", rejected["a18_test"])

    def test_hard_deny_overrides_policy(self):
        with self.assertRaises(ValueError):
            policy.validate_site_policy("a18_test", {
                "access_mode": "browse_locked",
                "categories": {"1": "偷拍"},
            })

    def test_config_rejects_non_adult_key(self):
        with self.assertRaises(ValueError):
            build.validate_document({
                "spider": "",
                "sites": [{"key": "old_site", "categories": ["亚洲情色"]}],
            })

    def test_max_sites_is_twenty(self):
        candidates = []
        statuses = {}
        sites_policy = {}
        for index in range(25):
            key = "a18_site_%02d" % index
            candidates.append({**self.candidate, "key": key, "brand": key})
            statuses[key] = {
                **self.status["sites"]["a18_test"],
                "category_audit": {
                    **self.status["sites"]["a18_test"]["category_audit"],
                },
            }
            sites_policy[key] = self.policy["sites"]["a18_test"]
        policy_document = {"version": 1, "sites": sites_policy}
        status_document = {"sites": statuses}
        records, _ = build.select_sites(candidates, status_document, policy_document, True)
        self.assertEqual(len(records), 20)

    def test_aliyun_reachable_sites_rank_before_unreachable_sites(self):
        reachable = {
            **self.candidate,
            "key": "a18_reachable",
            "brand": "reachable",
            "aliyun_access": "reachable",
        }
        unreachable = {
            **self.candidate,
            "key": "a18_unreachable",
            "brand": "unreachable",
            "aliyun_access": "unreachable",
        }
        statuses = {}
        policies = {}
        for candidate in (reachable, unreachable):
            key = candidate["key"]
            statuses[key] = self.status["sites"]["a18_test"]
            policies[key] = self.policy["sites"]["a18_test"]
        records, rejected = build.select_sites(
            [unreachable, reachable],
            {"sites": statuses},
            {"version": 1, "sites": policies},
            True,
        )
        self.assertEqual(rejected, {})
        self.assertEqual(
            [record["item"]["key"] for record in records],
            ["a18_reachable", "a18_unreachable"],
        )

    def test_same_brand_prefers_aliyun_reachable_mirror(self):
        primary = {
            **self.candidate,
            "aliyun_access": "unreachable",
        }
        mirror = {
            **self.candidate,
            "key": "a18_test_mirror",
            "api": "https://mirror.example.com/api.php/provide/vod/",
            "aliyun_access": "reachable",
        }
        statuses = {}
        policies = {}
        for candidate in (primary, mirror):
            key = candidate["key"]
            statuses[key] = self.status["sites"]["a18_test"]
            policies[key] = self.policy["sites"]["a18_test"]
        records, rejected = build.select_sites(
            [primary, mirror],
            {"sites": statuses},
            {"version": 1, "sites": policies},
            True,
        )
        self.assertEqual(rejected, {})
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["item"]["key"], "a18_test_mirror")

    def test_aliyun_only_excludes_unreachable_sites(self):
        reachable = {
            **self.candidate,
            "key": "a18_reachable",
            "brand": "reachable",
            "aliyun_access": "reachable",
        }
        unreachable = {
            **self.candidate,
            "key": "a18_unreachable",
            "brand": "unreachable",
            "aliyun_access": "unreachable",
        }
        statuses = {}
        policies = {}
        for candidate in (reachable, unreachable):
            key = candidate["key"]
            statuses[key] = self.status["sites"]["a18_test"]
            policies[key] = self.policy["sites"]["a18_test"]
        records, rejected = build.select_sites(
            [unreachable, reachable],
            {"sites": statuses},
            {"version": 1, "sites": policies},
            True,
            aliyun_only=True,
        )
        self.assertEqual(
            [record["item"]["key"] for record in records], ["a18_reachable"]
        )
        self.assertIn("not verified reachable from Aliyun", rejected["a18_unreachable"])

    def test_local_relay_rewrites_api_and_allows_http(self):
        records, _ = self.select()
        document = build.render(
            records, local_preview=True, relay_base_url="http://192.168.1.23:8940"
        )
        self.assertEqual(
            document["sites"][0]["api"],
            "http://192.168.1.23:8940/cms/a18_test",
        )
        build.validate_document(document, allow_http=True)
        with self.assertRaises(ValueError):
            build.validate_document(document)

    def test_cloud_preview_label_and_direct_https_api(self):
        records, _ = self.select()
        document = build.render(
            records, local_preview=True, preview_label="云端预览"
        )
        site = document["sites"][0]
        self.assertTrue(site["name"].startswith("[云端预览] "))
        self.assertEqual(site["api"], self.candidate["api"])
        build.validate_document(document)

    def test_custom_site_uses_isolated_site_jar_and_relay(self):
        item = {
            "key": "a18_51hub",
            "name": "51短剧",
            "type": 3,
            "api": "csp_TvSource51Hub",
            "jar_path": "jar/tvsource-51hub-v1.jar",
            "site": "https://51djweb.com",
            "searchable": 1,
            "timeout": 30,
            "review_status": "local_preview",
        }
        records = [{
            "custom": True,
            "item": item,
            "categories": ["AI成人短剧", "AI成人漫剧"],
        }]
        document = build.render(
            records,
            local_preview=True,
            relay_base_url="http://192.168.1.23:8940",
            jar_base_url="http://192.168.1.23:8940",
            hub51_base_url="http://192.168.1.23:8940/hub51",
        )
        site = document["sites"][0]
        self.assertEqual(site["type"], 3)
        self.assertEqual(site["api"], "csp_TvSource51Hub")
        self.assertTrue(site["jar"].endswith("/jar/tvsource-51hub-v1.jar"))
        self.assertEqual(document["spider"], site["jar"])
        self.assertEqual(json.loads(site["ext"])["base"], "http://192.168.1.23:8940/hub51")
        self.assertTrue(json.loads(site["ext"])["imageProxy"])
        build.validate_document(document, allow_http=True)
        with self.assertRaises(ValueError):
            build.validate_document(document)

    def test_custom_site_allowlist_and_production_review(self):
        document = {
            "version": 1,
            "sites": [{
                "key": "a18_51hub",
                "name": "51短剧",
                "type": 3,
                "api": "csp_Unknown",
                "jar_path": "jar/tvsource-51hub-v1.jar",
                "site": "https://51djweb.com",
                "searchable": 0,
                "review_status": "local_preview",
                "categories": ["AI成人短剧"],
            }],
        }
        with self.assertRaises(ValueError):
            build.select_custom_sites(document, local_preview=True)
        document["sites"][0]["api"] = "csp_TvSource51Hub"
        self.assertEqual(len(build.select_custom_sites(document, local_preview=True)), 1)
        with self.assertRaises(ValueError):
            build.select_custom_sites(document, local_preview=False)

    def test_cloud_custom_site_enables_image_proxy_without_cms_relay(self):
        item = {
            "key": "a18_51hub",
            "name": "51短剧",
            "type": 3,
            "api": "csp_TvSource51Hub",
            "jar_path": "jar/tvsource-51hub-v1.jar",
            "site": "https://51djweb.com",
            "searchable": 1,
            "review_status": "local_preview",
        }
        records = [{"custom": True, "item": item, "categories": ["AI成人短剧"]}]
        document = build.render(
            records,
            local_preview=True,
            jar_base_url="https://example.com/secret",
            hub51_base_url="https://example.com/secret/hub51",
        )
        options = json.loads(document["sites"][0]["ext"])
        self.assertTrue(options["imageProxy"])
        self.assertEqual(options["base"], "https://example.com/secret/hub51")
        self.assertEqual(document["sites"][0]["api"], "csp_TvSource51Hub")

    def test_cms_site_cannot_smuggle_jar_or_ext(self):
        document = {
            "spider": "",
            "sites": [{
                "key": "a18_test",
                "type": 1,
                "api": "https://example.com/api.php/provide/vod/",
                "jar": "https://example.com/evil.jar",
                "searchable": 0,
                "quickSearch": 0,
                "categories": ["亚洲情色"],
            }],
        }
        with self.assertRaises(ValueError):
            build.validate_document(document)

    def test_custom_site_requires_matching_global_preload_jar(self):
        jar = "https://example.com/tvsource-51hub-v1.jar"
        site = {
            "key": "a18_51hub",
            "name": "51短剧",
            "type": 3,
            "api": "csp_TvSource51Hub",
            "jar": jar,
            "ext": json.dumps({
                "site": "https://51djweb.com",
                "base": "https://example.com/hub51",
            }),
            "searchable": 1,
            "quickSearch": 1,
            "categories": ["AI成人短剧"],
        }
        document = {"spider": "", "sites": [site]}
        with self.assertRaisesRegex(ValueError, "preload"):
            build.validate_document(document)
        document["spider"] = jar
        build.validate_document(document)


class RelayTests(unittest.TestCase):
    def setUp(self):
        self.registry = serve.RelayRegistry.__new__(serve.RelayRegistry)
        self.registry.candidates = {
            "a18_test": {
                "key": "a18_test",
                "type": 1,
                "api": "https://example.com/api.php/provide/vod/",
            }
        }
        self.registry.policies = {
            "a18_test": {"categories": {"1": "亚洲情色"}}
        }

    def test_category_query_is_locked_to_policy(self):
        url = self.registry.upstream_url("a18_test", {
            "ac": ["detail"], "t": ["1"], "pg": ["2"], "f": ["{}"]
        })
        self.assertIn("ac=detail", url)
        self.assertIn("t=1", url)
        self.assertIn("pg=2", url)

    def test_unapproved_category_is_rejected(self):
        with self.assertRaises(ValueError):
            self.registry.upstream_url("a18_test", {
                "ac": ["detail"], "t": ["99"], "pg": ["1"]
            })

    def test_search_and_unknown_parameters_are_rejected(self):
        with self.assertRaises(ValueError):
            self.registry.upstream_url("a18_test", {"wd": ["test"]})
        with self.assertRaises(ValueError):
            self.registry.upstream_url("a18_test", {
                "ac": ["detail"], "t": ["1"], "foo": ["bar"]
            })

    def test_detail_ids_are_allowed_without_category(self):
        url = self.registry.upstream_url("a18_test", {
            "ac": ["detail"], "ids": ["123"], "pg": ["1"]
        })
        self.assertIn("ids=123", url)

    def test_json_response_filters_unapproved_home_rows(self):
        candidate = {"type": 1}
        body = json.dumps({
            "class": [
                {"type_id": 1, "type_name": "亚洲情色"},
                {"type_id": 99, "type_name": "未复核"},
            ],
            "list": [
                {"vod_id": 1, "type_id": 1},
                {"vod_id": 2, "type_id": 99},
                {"vod_id": 3},
            ],
        }).encode("utf-8")
        filtered = json.loads(serve.filter_response(candidate, self.registry.policies["a18_test"], body))
        self.assertEqual([item["type_id"] for item in filtered["class"]], [1])
        self.assertEqual([item["vod_id"] for item in filtered["list"]], [1])

    def test_xml_response_filters_unapproved_home_rows(self):
        candidate = {"type": 0}
        body = """<?xml version="1.0"?><rss><class>
        <ty id="1">亚洲情色</ty><ty id="99">未复核</ty></class><list>
        <video><tid>1</tid><vod_id>1</vod_id></video>
        <video><tid>99</tid><vod_id>2</vod_id></video>
        </list></rss>""".encode("utf-8")
        filtered = serve.filter_response(candidate, self.registry.policies["a18_test"], body).decode()
        self.assertIn("<vod_id>1</vod_id>", filtered)
        self.assertNotIn("<vod_id>2</vod_id>", filtered)
        self.assertNotIn('id="99"', filtered)


class Hub51RelayTests(unittest.TestCase):
    def test_category_route_is_fixed(self):
        url, referer, content_type = hub51.build_upstream("/hub51/ai-duanju/2/")
        self.assertEqual(url, "https://51djweb.com/ai-duanju/2/")
        self.assertTrue(content_type.startswith("text/html"))
        with self.assertRaises(hub51.Rejected):
            hub51.build_upstream("/hub51/unknown/")
        with self.assertRaises(hub51.Rejected):
            hub51.build_upstream("/hub51/ai-duanju/", "wd=test")

    def test_video_and_play_routes_validate_ids_and_episodes(self):
        url, referer, _ = hub51.build_upstream("/hub51/video/15017/")
        self.assertEqual(url, "https://51djweb.com/video/15017/")
        self.assertIn("/video/15017/", referer)
        url, _, content_type = hub51.build_upstream(
            "/hub51/api/videos/15017/play", "ep=2&page_texts=0"
        )
        self.assertEqual(
            url,
            "https://51djweb.com/api/videos/15017/play?ep=2&page_texts=0",
        )
        self.assertTrue(content_type.startswith("application/json"))
        with self.assertRaises(hub51.Rejected):
            hub51.build_upstream("/hub51/api/videos/15017/play", "ep=0")
        with self.assertRaises(hub51.Rejected):
            hub51.build_upstream("/hub51/api/videos/15017/play", "ep=1&url=evil")

    def test_search_route_re_encodes_one_keyword_segment(self):
        url, _, _ = hub51.build_upstream(
            "/hub51/search/video/%E4%B8%8D%E6%8C%A8/2/"
        )
        self.assertEqual(
            url,
            "https://51djweb.com/search/video/%E4%B8%8D%E6%8C%A8/2/",
        )
        with self.assertRaises(hub51.Rejected):
            hub51.build_upstream("/hub51/search/video/a%2Fb/")

    def test_image_route_allows_only_fixed_cdn_and_real_images(self):
        image_url = "https://pic.tukqxb.cn/upload/a.jpg"
        upstream, referer, _ = hub51.build_image_upstream(
            "url=" + urllib.parse.quote(image_url, safe="")
        )
        self.assertEqual(upstream, image_url)
        self.assertEqual(referer, "https://51djweb.com/")
        self.assertEqual(hub51.image_content_type(b"\xff\xd8\xff\xe0test"), "image/jpeg")
        self.assertEqual(
            hub51.image_content_type(b"\x89PNG\r\n\x1a\ntest"), "image/png"
        )
        with self.assertRaises(hub51.Rejected):
            hub51.build_image_upstream("url=" + urllib.parse.quote("https://evil.example/a.jpg", safe=""))
        with self.assertRaises(hub51.Rejected):
            hub51.build_image_upstream("url=" + urllib.parse.quote("http://pic.tukqxb.cn/a.jpg", safe=""))
        with self.assertRaises(hub51.Rejected):
            hub51.build_image_upstream("url=" + urllib.parse.quote(image_url, safe="") + "&url=https://evil.example/a.jpg")
        with self.assertRaises(hub51.Rejected):
            hub51.image_content_type(b"<html>not an image</html>")

    @unittest.skipUnless(shutil.which("openssl"), "openssl is required for image decryption")
    def test_encrypted_image_is_decrypted(self):
        plaintext = b"\xff\xd8\xff\xe0" + b"\x00" * 28
        encrypted = subprocess.run(
            [
                "openssl", "enc", "-e", "-aes-128-cbc", "-nosalt", "-nopad",
                "-K", hub51.IMAGE_KEY.hex(), "-iv", hub51.IMAGE_IV.hex(),
            ],
            input=plaintext,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
        ).stdout
        self.assertEqual(hub51.decode_image(encrypted), plaintext)


class HuangTaoRelayTests(unittest.TestCase):
    def test_category_detail_search_and_play_routes(self):
        url, referer, content_type = huangtao.build_upstream(
            "/huangtao/ai-duanju/2/", upstream="https://example.test"
        )
        self.assertEqual(url, "https://example.test/ai-duanju/2/")
        self.assertIn("text/html", content_type)
        self.assertTrue(referer.startswith("https://example.test/"))

        url, _, _ = huangtao.build_upstream("/huangtao/video/40289/")
        self.assertEqual(url, "https://a0de7.sezbfidww.cc/video/40289/")

        path = "/huangtao/api/videos/40289/play"
        self.assertTrue(huangtao.is_playback(path))
        url, _, content_type = huangtao.build_upstream(path, "ep=2")
        self.assertEqual(
            url,
            "https://a0de7.sezbfidww.cc/api/videos/40289/episodes/2/playback",
        )
        self.assertIn("application/json", content_type)
        with self.assertRaises(hub51.Rejected):
            huangtao.build_upstream(path, "ep=2&page_texts=0")
        with self.assertRaises(hub51.Rejected):
            huangtao.build_upstream("/huangtao/unknown/")

        url, _, _ = huangtao.build_upstream(
            "/huangtao/search/video/%E5%89%91%E9%81%93/2/"
        )
        self.assertEqual(
            url,
            "https://a0de7.sezbfidww.cc/search/video/%E5%89%91%E9%81%93/2/",
        )

    def test_image_allowlist_and_custom_registry(self):
        image_url = "https://pic.hfdqcn.cn/upload/a.jpg"
        upstream, referer, _ = hub51.build_image_upstream(
            "url=" + urllib.parse.quote(image_url, safe=""),
            upstream="https://a0de7.sezbfidww.cc",
            image_hosts=huangtao.IMAGE_HOSTS,
        )
        self.assertEqual(upstream, image_url)
        self.assertIn("a0de7.sezbfidww.cc", referer)
        with self.assertRaises(hub51.Rejected):
            hub51.build_image_upstream(
                "url=" + urllib.parse.quote("https://evil.example/a.jpg", safe=""),
                image_hosts=huangtao.IMAGE_HOSTS,
            )

        registry = serve.CustomSiteRegistry(
            os.path.join(ROOT, "sources", "custom_sites.json")
        )
        self.assertEqual(set(registry.sites), {"hub51", "huangtao", "crd91", "beer"})
        self.assertEqual(
            registry.sites["huangtao"]["origin"],
            "https://a0de7.sezbfidww.cc",
        )

    def test_custom_sites_share_jar_but_use_separate_relays(self):
        items = []
        for key, api, name, categories in (
            ("a18_51hub", "csp_TvSource51Hub", "51短剧", ["AI成人短剧"]),
            ("a18_huangtao", "csp_TvSourceHuangTao", "黄桃短剧", ["AI短剧"]),
            ("a18_91crdjai", "csp_TvSource91Crd", "91短剧", ["成人短剧"]),
            ("a18_beer", "csp_TvSourceBeer", "51吃瓜", ["AI成人短剧"]),
        ):
            items.append({
                "custom": True,
                "item": {
                    "key": key,
                    "name": name,
                    "type": 3,
                    "api": api,
                    "jar_path": "jar/tvsource-51hub-v4.jar",
                    "site": "https://example.test",
                    "relay_path": build.CUSTOM_RELAY_PATHS[key],
                    "searchable": 0 if key == "a18_beer" else 1,
                    "review_status": "local_preview",
                },
                "categories": categories,
            })
        document = build.render(
            items,
            local_preview=True,
            jar_base_url="https://tv.example/secret",
            custom_relay_origin="https://tv.example/secret",
        )
        self.assertEqual(len({site["jar"] for site in document["sites"]}), 1)
        self.assertEqual(document["spider"], document["sites"][0]["jar"])
        bases = {
            site["key"]: json.loads(site["ext"])["base"]
            for site in document["sites"]
        }
        self.assertEqual(bases["a18_51hub"], "https://tv.example/secret/hub51")
        self.assertEqual(bases["a18_huangtao"], "https://tv.example/secret/huangtao")
        self.assertEqual(bases["a18_91crdjai"], "https://tv.example/secret/crd91")
        self.assertEqual(bases["a18_beer"], "https://tv.example/secret/beer")
        build.validate_document(document, allow_http=True)

        with self.assertRaises(ValueError):
            build.render(
                items,
                local_preview=True,
                jar_base_url="https://tv.example/secret",
                hub51_base_url="https://tv.example/secret/hub51",
            )


class Crd91RelayTests(unittest.TestCase):
    def test_category_detail_search_and_play_routes(self):
        url, _, content_type = crd91.build_upstream("/crd91/duanju/2/")
        self.assertEqual(url, "https://thu.elqpbtlo.cc/duanju/page/2/")
        self.assertIn("text/html", content_type)
        url, _, _ = crd91.build_upstream("/crd91/manju/")
        self.assertEqual(url, "https://thu.elqpbtlo.cc/manju/")

        url, referer, _ = crd91.build_upstream("/crd91/video/duanju/15610/")
        self.assertEqual(url, "https://thu.elqpbtlo.cc/duanju/15610/1/")
        self.assertIn("/duanju/15610/1/", referer)

        path = "/crd91/api/videos/15610/play"
        self.assertTrue(crd91.is_playback(path))
        url, _, content_type = crd91.build_upstream(path, "ep=2")
        self.assertEqual(
            url,
            "https://thu.elqpbtlo.cc/api/videos/15610/episodes/2/playback",
        )
        self.assertIn("application/json", content_type)
        with self.assertRaises(hub51.Rejected):
            crd91.build_upstream(path, "ep=2&page_texts=0")
        with self.assertRaises(hub51.Rejected):
            crd91.build_upstream("/crd91/video/xiaoshuo/15610/")

        url, _, _ = crd91.build_upstream(
            "/crd91/search/video/%E6%80%BB%E8%A3%81/2/"
        )
        self.assertEqual(
            url,
            "https://thu.elqpbtlo.cc/search/%E6%80%BB%E8%A3%81/page/2/",
        )
        with self.assertRaises(hub51.Rejected):
            crd91.build_upstream("/crd91/unknown/")

    def test_image_allowlist(self):
        image_url = "https://pic.hfdqcn.cn/upload/a.jpg"
        upstream, _, _ = hub51.build_image_upstream(
            "url=" + urllib.parse.quote(image_url, safe=""),
            upstream="https://thu.elqpbtlo.cc",
            image_hosts=crd91.IMAGE_HOSTS,
        )
        self.assertEqual(upstream, image_url)
        with self.assertRaises(hub51.Rejected):
            hub51.build_image_upstream(
                "url=" + urllib.parse.quote("https://evil.example/a.jpg", safe=""),
                image_hosts=crd91.IMAGE_HOSTS,
            )


class BeerRelayTests(unittest.TestCase):
    def test_category_detail_and_rejected_routes(self):
        url, referer, content_type = beer.build_upstream("/beer/category/cbdj/")
        self.assertEqual(url, "https://beer.nsgztdfs.cc/category/cbdj/")
        self.assertEqual(referer, "https://beer.nsgztdfs.cc/")
        self.assertIn("text/html", content_type)
        url, _, _ = beer.build_upstream("/beer/category/51djc/2/")
        self.assertEqual(url, "https://beer.nsgztdfs.cc/category/51djc/2/")
        url, _, _ = beer.build_upstream("/beer/category/yczq/")
        self.assertEqual(url, "https://beer.nsgztdfs.cc/category/yczq/")
        url, _, _ = beer.build_upstream("/beer/category/mrds/")
        self.assertEqual(url, "https://beer.nsgztdfs.cc/category/mrds/")
        url, referer, _ = beer.build_upstream("/beer/video/289276/")
        self.assertEqual(url, "https://beer.nsgztdfs.cc/archives/289276/")
        self.assertIn("/archives/289276/", referer)

        for path, query in (
            ("/beer/category/xsxy/", ""),
            ("/beer/category/whhj/", ""),
            ("/beer/category/cbdj/0/", ""),
            ("/beer/category/cbdj/2/", "page=3"),
            ("/beer/video/not-an-id/", ""),
            ("/beer/search/test/", ""),
            ("/beer/image?url=https%3A%2F%2Fevil.example%2Fa.jpg", ""),
        ):
            with self.assertRaises(hub51.Rejected):
                beer.build_upstream(path, query)

    def test_image_allowlist(self):
        image_url = "https://pic.ksfwni.cn/upload/a.jpeg"
        upstream, _, _ = hub51.build_image_upstream(
            "url=" + urllib.parse.quote(image_url, safe=""),
            upstream="https://beer.nsgztdfs.cc",
            image_hosts=beer.IMAGE_HOSTS,
        )
        self.assertEqual(upstream, image_url)
        with self.assertRaises(hub51.Rejected):
            hub51.build_image_upstream(
                "url=" + urllib.parse.quote("https://evil.example/a.jpg", safe=""),
                image_hosts=beer.IMAGE_HOSTS,
            )

    def test_search_must_remain_disabled(self):
        document = {
            "version": 1,
            "sites": [{
                "key": "a18_beer",
                "name": "51吃瓜",
                "type": 3,
                "api": "csp_TvSourceBeer",
                "jar_path": "jar/tvsource-51hub-v7.jar",
                "site": "https://beer.nsgztdfs.cc",
                "relay_path": "beer",
                "searchable": 1,
                "review_status": "local_preview",
                "categories": ["AI成人短剧"],
            }],
        }
        with self.assertRaises(ValueError):
            build.select_custom_sites(document, local_preview=True)
        document["sites"][0]["searchable"] = 0
        self.assertEqual(
            len(build.select_custom_sites(document, local_preview=True)), 1
        )


if __name__ == "__main__":
    unittest.main()
