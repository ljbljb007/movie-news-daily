"""Unit tests for Movie News Aggregator (pure stdlib)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from dedup import assign_pre_clusters, detect_snapshot_anomalies, score_and_prefilter
from extractor import extract_article_from_html
from http_client import _detect_block, build_douban_headers
from renderer import render_html_digest, render_markdown_digest
from sources import parse_box_wan, parse_rss_or_atom
from storage import Storage


class TestMovieAggregator(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.storage = Storage(Path(self.tmp.name))

    def tearDown(self) -> None:
        self.storage.close()
        self.tmp.cleanup()

    def test_douban_android_headers(self) -> None:
        ref = "https://m.douban.com/subject_collection/movie_showing"
        h = build_douban_headers(referer=ref)
        self.assertIn("Android", h["User-Agent"])
        self.assertEqual(h["Referer"], ref)
        self.assertEqual(h["Origin"], "https://m.douban.com")
        self.assertEqual(h["Sec-Fetch-Site"], "same-origin")
        self.assertIn("application/json", h["Accept"])

    def test_block_detection_and_circuit_breaker(self) -> None:
        self.assertIsNotNone(_detect_block("https://sec.douban.com/a", 200, "<html></html>"))
        self.assertIsNotNone(_detect_block("https://m.douban.com/", 403, "Forbidden"))
        self.assertIsNone(_detect_block("https://m.douban.com/rexxar/api/v2/x", 200, '{"ok":1}'))

        self.storage.record_source_failure("douban_showing", "HTTP 403", is_rate_limit=True)
        in_cd, reason = self.storage.is_source_in_cooldown("douban_showing")
        self.assertTrue(in_cd)
        self.assertIn("HTTP 403", reason)

        self.storage.record_source_success("douban_showing")
        in_cd2, _ = self.storage.is_source_in_cooldown("douban_showing")
        self.assertFalse(in_cd2)

    def test_rss_atom_and_malformed_fallback(self) -> None:
        rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">
          <channel><item>
            <title>Dune &amp; &ldquo;Messiah&rdquo; Sets 2027 Date</title>
            <link>https://example.com/dune-3</link>
            <description>&lt;p&gt;Warner Bros. confirmed the release.&lt;/p&gt;</description>
            <pubDate>Mon, 07 Dec 2026 08:00:00 +0000</pubDate>
          </item></channel>
        </rss>"""
        items = parse_rss_or_atom(rss_xml)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], 'Dune & “Messiah” Sets 2027 Date')
        self.assertEqual(items[0]["url"], "https://example.com/dune-3")

        malformed_xml = """<rss><channel><item>
          <title>Fallback Item</title>
          <link>https://example.com/fallback</link>
          <description><![CDATA[Broken unclosed cdata</description>
        </item></channel></rss>"""
        fb_items = parse_rss_or_atom(malformed_xml)
        self.assertEqual(len(fb_items), 1)
        self.assertEqual(fb_items[0]["title"], "Fallback Item")

    def test_article_extraction_strips_js_and_prefers_json_ld(self) -> None:
        html_with_js_and_ld = """
        <html><head>
        <script>var x = "<p>OBFUSCATED JS LEAK MUST NOT APPEAR</p>";</script>
        <script type="application/ld+json">
          {"@type": "NewsArticle", "articleBody": "Warner Bros. officially announced that Dune Part Three will open in IMAX theaters worldwide with expanded 70mm prints and new cast additions."}
        </script>
        </head><body><p>Short</p></body></html>
        """
        txt, method = extract_article_from_html(html_with_js_and_ld)
        self.assertEqual(method, "json_ld")
        self.assertIn("Warner Bros.", txt)
        self.assertNotIn("OBFUSCATED JS LEAK", txt)

        html_p_only = """
        <html><body>
          <script>function fake(){ return "<p>JS INSIDE SCRIPT SHOULD BE STRIPPED COMPLETELY</p>"; }</script>
          <nav><p>Home Movies Subscribe Newsletter</p></nav>
          <article>
            <p>1905电影网讯 电影&ldquo;不可逾越&rdquo;今日正式官宣定档，导演及主创团队亮相发布会并公布首款预告。</p>
            <p>影片聚焦一线反腐与商业黑幕侦查，预计将在全国IMAX及杜比影院同步上映，引发业界高度期待。</p>
          </article>
        </body></html>
        """
        txt2, method2 = extract_article_from_html(html_p_only)
        self.assertEqual(method2, "article_p")
        self.assertIn("“不可逾越”", txt2)
        self.assertNotIn("JS INSIDE SCRIPT", txt2)

    def test_parse_box_wan_and_snapshot_anomalies(self) -> None:
        self.assertEqual(parse_box_wan("154.31亿"), 1543100.0)
        self.assertEqual(parse_box_wan("29.15", "万"), 29.15)

        self.storage.insert_snapshots([
            {"platform": "douban", "movie_id": "1001", "title": "测试新片", "rating": 0.0, "rating_count": 200, "rank": 1, "chart_type": "movie_showing"},
            {"platform": "maoyan", "movie_id": "2001", "title": "票房大片", "box_total_wan": 9800.0, "box_total_desc": "9800万", "rank": 1, "chart_type": "maoyan_boxoffice"},
        ])
        new_snaps = [
            {"platform": "douban", "movie_id": "1001", "title": "测试新片", "rating": 8.4, "rating_count": 1200, "rank": 1, "chart_type": "movie_showing", "extra": {}},
            {"platform": "maoyan", "movie_id": "2001", "title": "票房大片", "box_total_wan": 10500.0, "box_total_desc": "1.05亿", "box_rate": "30%", "show_rate": "25%", "rank": 1, "chart_type": "maoyan_boxoffice", "extra": {}},
        ]
        sigs = detect_snapshot_anomalies(self.storage, new_snaps)
        titles = [s["title"] for s in sigs]
        self.assertTrue(any("豆瓣开分" in t and "8.4" in t for t in titles))
        self.assertTrue(any("票房破关" in t and "1.00亿" in t for t in titles))

    def test_prefilter_precluster_and_cross_hour_merge(self) -> None:
        items = [
            {
                "id": "it_1",
                "source_id": "rss_variety",
                "source_name": "Variety Film",
                "category": "industry",
                "lang": "en",
                "title": "‘Dune 3’ Sets IMAX Release Window",
                "url": "https://variety.com/dune-3",
                "desc": "Warner Bros confirms release date.",
            },
            {
                "id": "it_2",
                "source_id": "rss_deadline",
                "source_name": "Deadline Film",
                "category": "industry",
                "lang": "en",
                "title": "‘Dune 3’ Lands Worldwide IMAX Deal",
                "url": "https://deadline.com/dune-3",
                "desc": "Exclusive report.",
            },
            {
                "id": "it_3",
                "source_id": "rss_collider",
                "source_name": "Collider Movies",
                "category": "news",
                "lang": "en",
                "title": "10 Movies You Forgot About From 2005",
                "url": "https://collider.com/forgot",
                "desc": "Quiz and ranked list.",
            },
        ]
        score_and_prefilter(items, {"watch_keywords": ["IMAX"], "mute_keywords": []})
        assign_pre_clusters(items)
        self.assertEqual(items[0]["pre_cluster_key"], items[1]["pre_cluster_key"])
        self.assertGreater(items[0]["signal_score"], items[2]["signal_score"])

        self.storage.upsert_raw_items(items)
        res1 = self.storage.save_or_merge_cluster(
            {
                "source_item_ids": ["it_1"],
                "category": "release",
                "importance": "A",
                "title_zh": "《沙丘3》敲定全球 IMAX 上映档期",
                "title_orig": "‘Dune 3’ Sets IMAX Release Window",
                "summary_zh": "华纳确认《沙丘3》将登陆全球 IMAX 银幕。",
                "key_points": ["华纳官宣档期"],
                "movie_entities": ["沙丘3"],
            },
            digest_date="2026-12-07",
        )
        cid = res1["cluster_id"]
        res2 = self.storage.save_or_merge_cluster(
            {
                "merge_into_cluster_id": cid,
                "source_item_ids": ["it_2"],
                "category": "release",
                "importance": "S",
                "title_zh": "",
                "summary_zh": "Deadline 补充披露本片将采用全画幅 70mm 胶片拷贝。",
                "key_points": ["采用 70mm 胶片拷贝"],
                "movie_entities": ["IMAX"],
            },
            digest_date="2026-12-07",
        )
        self.assertEqual(res2["action"], "merged")
        self.assertEqual(res2["source_count"], 2)

        clusters = self.storage.list_clusters("2026-12-07")
        self.assertEqual(len(clusters), 1)
        self.assertEqual(clusters[0]["importance"], "S")
        self.assertEqual(len(clusters[0]["sources"]), 2)
        self.assertEqual(len(clusters[0]["timeline"]), 2)

        payload = {
            "date": "2026-12-07",
            "generated_at": "2026-12-07T21:00:00+08:00",
            "clusters": clusters,
            "box_overview": {"nation_box": "151.1万", "show_count_desc": "32.7万", "view_count_desc": "3.9万"},
            "maoyan_top": [{"rank": 1, "title": "悲惨世界", "box_today_wan": 29.3, "box_total_desc": "739.9万", "box_rate": "19.3%", "show_rate": "5.1%", "extra": {"today_box": "29.31万", "release_info": "上映4天"}}],
            "douban_showing": [{"title": "悲惨世界", "rating": 8.3}],
            "douban_weekly": [{"title": "一切如你所见", "rating": 8.5}],
            "degraded_sources": [{"source_id": "test_src", "source_name": "测试降级源", "error": "HTTP 429"}],
            "stats": {"raw_total": 12},
        }
        md = render_markdown_digest(payload)
        self.assertIn("《沙丘3》敲定全球 IMAX 上映档期", md)
        self.assertIn("已合并 2 个信息源", md)
        self.assertIn("测试降级源", md)

        html_doc = render_html_digest(payload)
        self.assertIn("<!DOCTYPE html>", html_doc)
        self.assertIn("悲惨世界", html_doc)
        self.assertIn("合并 2 源", html_doc)


if __name__ == "__main__":
    unittest.main()
