"""台帳・スケジューラ・取り込み・売上インポートのテスト."""
import re
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from urokakomon.analytics.kdp_report import _match_columns, _norm_date, _num, import_kdp_csv  # noqa: E402
from urokakomon.ingest.blog import normalize_date, parse_feed  # noqa: E402
from urokakomon.ingest.html_text import extract  # noqa: E402
from urokakomon.market.copy import _shorten  # noqa: E402
from urokakomon.market.scheduler import next_slots, spread_weekly  # noqa: E402
from urokakomon.market.shorts import scene_svg, wrap  # noqa: E402
from urokakomon.market.x_client import _oauth_header  # noqa: E402
from urokakomon.store import Store  # noqa: E402
from urokakomon.util import JST, iso, jp_len, now_jst, sha1  # noqa: E402


class TestStore(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = Store(self.tmp / "t.sqlite3")

    def tearDown(self):
        self.store.close()

    def _article(self, url: str) -> dict:
        return {"id": sha1(url), "source": "s", "url": url, "title": "t",
                "published_at": "2025-01-01", "text": "本文" * 500, "chars": 1000,
                "fetched_at": iso(now_jst())}

    def test_article_upsert_is_idempotent(self):
        row = self._article("https://ex.com/1")
        self.assertTrue(self.store.upsert_article(row))    # 新規
        self.assertFalse(self.store.upsert_article(row))   # 2回目は更新扱い
        self.assertEqual(len(self.store.articles()), 1)

    def test_mark_used_excludes_from_unused(self):
        row = self._article("https://ex.com/2")
        self.store.upsert_article(row)
        self.store.mark_used([row["id"]], "book-a")
        self.assertEqual(len(self.store.articles(unused_only=True)), 0)
        # 同じ本で二重に登録しない
        self.store.mark_used([row["id"]], "book-a")
        self.assertEqual(self.store.article(row["id"])["used_in"], "book-a")

    def test_queue_post_dedup(self):
        args = dict(channel="x", kind="single", body="本文", scheduled_at=iso(now_jst()),
                    dedup_key="k1")
        self.assertIsNotNone(self.store.queue_post(**args))
        self.assertIsNone(self.store.queue_post(**args))   # 重複投稿を防ぐ
        self.assertEqual(len(self.store.queued_posts()), 1)

    def test_due_posts_respects_schedule(self):
        future = datetime(2099, 1, 1, tzinfo=JST)
        self.store.queue_post(channel="x", kind="single", body="未来", dedup_key="f",
                              scheduled_at=iso(future))
        self.store.queue_post(channel="x", kind="single", body="過去", dedup_key="p",
                              scheduled_at=iso(datetime(2020, 1, 1, tzinfo=JST)))
        due = self.store.due_posts(iso(now_jst()))
        self.assertEqual([d["body"] for d in due], ["過去"])

    def test_chapter_text_is_not_wiped_by_metadata_update(self):
        self.store.upsert_chapter("b", 1, title="章", text="原稿本文")
        self.store.upsert_chapter("b", 1, title="章（改題）", summary="要約")
        ch = self.store.chapters("b")[0]
        self.assertEqual(ch["text"], "原稿本文")
        self.assertEqual(ch["title"], "章（改題）")

    def test_cost_budget_tracking(self):
        self.store.add_cost("claude-opus-5", 1000, 2000, 1.25, "test")
        self.assertAlmostEqual(self.store.cost_today(), 1.25)


class TestScheduler(unittest.TestCase):
    def test_slots_are_future_and_ordered(self):
        start = datetime(2026, 8, 18, 13, 0, tzinfo=JST)
        slots = next_slots([7, 12, 21], 5, start)
        self.assertEqual(len(slots), 5)
        self.assertTrue(all(s > start for s in slots))
        self.assertEqual(slots, sorted(slots))
        self.assertEqual(slots[0].hour, 21)   # 当日の残り枠から埋まる

    def test_weekly_spread(self):
        start = datetime(2026, 8, 18, 13, 0, tzinfo=JST)
        slots = spread_weekly([19], 4, 1, start)
        self.assertEqual(len(slots), 4)
        self.assertTrue(all(s.hour == 19 for s in slots))


class TestIngest(unittest.TestCase):
    def test_extract_drops_navigation_and_sidebar(self):
        html = ("<html><head><title>記事 | ブログ</title></head><body>"
                "<nav><a href='/'>ホーム</a></nav>"
                "<div class='sidebar'><a href='/r'>関連記事</a></div>"
                "<article class='entry-content'><h2>見出し</h2><p>" + "本文です。" * 60 + "</p></article>"
                "<footer>コピーライト</footer></body></html>")
        title, text, _ = extract(html)
        self.assertEqual(title, "記事 | ブログ")
        self.assertIn("本文です。", text)
        for noise in ("ホーム", "関連記事", "コピーライト"):
            self.assertNotIn(noise, text)

    def test_parse_rss_and_atom(self):
        rss = ("<rss version='2.0'><channel><item><title>記事1</title>"
               "<link>https://ex.com/1</link><pubDate>Mon, 05 Feb 2024 09:00:00 +0900</pubDate>"
               "</item></channel></rss>")
        entry = parse_feed(rss)[0]
        self.assertEqual(entry.url, "https://ex.com/1")
        self.assertEqual(normalize_date(entry.published), "2024-02-05")

        atom = ("<feed xmlns='http://www.w3.org/2005/Atom'><entry><title>A</title>"
                "<link rel='alternate' href='https://ex.com/a'/>"
                "<published>2024-03-01T10:00:00+09:00</published></entry></feed>")
        entry = parse_feed(atom)[0]
        self.assertEqual(entry.url, "https://ex.com/a")
        self.assertEqual(normalize_date(entry.published), "2024-03-01")

    def test_broken_feed_returns_empty(self):
        self.assertEqual(parse_feed("<rss><channel><item>"), [])


class TestSalesImport(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = Store(self.tmp / "t.sqlite3")

    def tearDown(self):
        self.store.close()

    def test_royalty_date_is_not_mistaken_for_royalty(self):
        header = ["Royalty Date", "Title", "ASIN/ISBN", "Marketplace",
                  "Net Units Sold", "KENP Read", "Royalty", "Currency"]
        cols = _match_columns(header)
        self.assertEqual(cols["date"], 0)
        self.assertEqual(cols["royalty"], 6)

    def test_japanese_headers(self):
        cols = _match_columns(["ロイヤリティ日", "タイトル", "ASIN", "マーケットプレイス",
                               "純売上部数", "KENP既読ページ数", "ロイヤリティ", "通貨"])
        self.assertEqual(cols["units"], 4)
        self.assertEqual(cols["royalty"], 6)

    def test_import_csv_and_dedup(self):
        csv_path = self.tmp / "royalty.csv"
        csv_path.write_text(
            "KDP ロイヤリティ推定レポート\n"
            "Royalty Date,Title,ASIN/ISBN,Marketplace,Net Units Sold,KENP Read,Royalty,Currency\n"
            "2026-07-01,テスト本,B0TEST0001,Amazon.co.jp,3,1200,\"1,050\",JPY\n"
            "07/02/2026,テスト本,B0TEST0001,Amazon.co.jp,1,400,350,JPY\n"
            "不正な行,,,,,,,\n", encoding="utf-8")
        stats = import_kdp_csv(self.store, csv_path)
        self.assertEqual(stats["imported"], 2)
        self.assertEqual(stats["skipped"], 1)
        again = import_kdp_csv(self.store, csv_path)
        self.assertEqual(again["imported"], 0)
        self.assertEqual(again["duplicated"], 2)
        rows = self.store.sales()
        self.assertEqual(rows[0]["date"], "2026-07-01")
        self.assertEqual(rows[0]["royalty"], 1050.0)
        self.assertEqual(rows[1]["date"], "2026-07-02")   # MM/DD/YYYY も解釈する

    def test_number_and_date_helpers(self):
        self.assertEqual(_num("¥1,234.56"), 1234.56)
        self.assertEqual(_num(""), 0.0)
        self.assertEqual(_norm_date("2026/07/15"), "2026-07-15")


class TestMarketingHelpers(unittest.TestCase):
    def test_shorten_keeps_within_limit(self):
        text = "あ" * 100 + "\n" + "い" * 100
        out = _shorten(text, 140)
        self.assertLessEqual(jp_len(out), 140)

    def test_jp_len_counts_fullwidth_as_one(self):
        self.assertEqual(jp_len("あいう"), 3)
        self.assertEqual(jp_len("abcd"), 2)

    def test_scene_svg_is_valid_xml(self):
        svg = scene_svg("ブログを本にするなら順番がすべて", 2, 6, "テスト")
        ET.fromstring(svg)
        self.assertIn('width="1080"', svg)

    def test_wrap_respects_width(self):
        for line in wrap("ブログを本にするなら、この順番でやると失敗しません", 11):
            self.assertLessEqual(jp_len(line), 11)

    def test_oauth_signature_shape(self):
        header = _oauth_header("POST", "https://api.x.com/2/tweets",
                               {"api_key": "CK", "api_secret": "CS",
                                "access_token": "AT", "access_token_secret": "ATS"})
        self.assertTrue(header.startswith("OAuth "))
        for key in ("oauth_consumer_key", "oauth_nonce", "oauth_timestamp",
                    "oauth_signature_method", "oauth_token", "oauth_version", "oauth_signature"):
            self.assertIn(key + '="', header)
        self.assertIn('oauth_signature_method="HMAC-SHA1"', header)
        # 署名は base64 を URL エンコードした形
        sig = re.search(r'oauth_signature="([^"]+)"', header).group(1)
        self.assertTrue(sig.endswith("%3D") or sig.endswith("%3D%3D") or len(sig) > 20)


if __name__ == "__main__":
    unittest.main()
