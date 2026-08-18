"""EPUB 生成の構造テスト（KDP に弾かれる典型的な不備を検出する）."""
import json
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from urokakomon.build.epub import build_epub  # noqa: E402
from urokakomon.build.markdown import to_xhtml_body  # noqa: E402
from urokakomon.config import Config  # noqa: E402
from urokakomon.store import Store  # noqa: E402


def make_cfg(tmp: Path) -> Config:
    return Config(raw={
        "company": {"name": "テスト出版", "pen_name": "テスト著者"},
        "book": {"language": "ja", "vertical_writing": False, "include_cta": True,
                 "reader": "テスト読者"},
        "paths": {"data_dir": str(tmp / "data"), "out_dir": str(tmp / "out")},
    })


class TestEpub(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.cfg = make_cfg(self.tmp)
        self.store = Store(self.cfg.db_path)
        self.store.upsert_book("test-book", title="テスト本", subtitle="副題",
                               plan_json=json.dumps({"concept": "テストの約束"}),
                               meta_json=json.dumps({"preface": "まえがきです。", "afterword": "あとがきです。"}))
        for i in range(1, 4):
            self.store.upsert_chapter("test-book", i, title=f"第{i}章のタイトル",
                                      summary="要約", text=f"## 見出し\n\n本文{i}。<&>記号も含む。")

    def tearDown(self):
        self.store.close()

    def test_epub_structure(self):
        path = build_epub(self.cfg, self.store, "test-book")
        self.assertTrue(path.exists())
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            # mimetype は先頭・無圧縮でなければ EPUB として無効
            self.assertEqual(names[0], "mimetype")
            self.assertEqual(z.getinfo("mimetype").compress_type, zipfile.ZIP_STORED)
            self.assertEqual(z.read("mimetype").decode(), "application/epub+zip")
            self.assertIn("META-INF/container.xml", names)
            self.assertIn("OEBPS/content.opf", names)
            self.assertIn("OEBPS/nav.xhtml", names)
            self.assertIn("OEBPS/toc.ncx", names)   # Kindle 変換系のために NCX も入れる
            self.assertIsNone(z.testzip())
            for name in names:
                if name.endswith((".xhtml", ".opf", ".ncx", ".xml")):
                    ET.fromstring(z.read(name))    # 例外なら不正な XML
            opf = z.read("OEBPS/content.opf").decode()
            self.assertIn("<dc:title>テスト本</dc:title>", opf)
            self.assertIn("dcterms:modified", opf)  # EPUB3 必須
            for i in range(1, 4):
                self.assertIn(f"OEBPS/text_{i:03d}.xhtml", names)

    def test_status_updated(self):
        build_epub(self.cfg, self.store, "test-book")
        self.assertEqual(self.store.book("test-book")["status"], "built")

    def test_requires_text(self):
        self.store.upsert_book("empty-book", title="空の本")
        with self.assertRaises(ValueError):
            build_epub(self.cfg, self.store, "empty-book")


class TestMarkdown(unittest.TestCase):
    def test_escaping_and_blocks(self):
        html = to_xhtml_body("## 見出し\n\n本文 <tag> & 記号\n\n- 項目1\n- 項目2\n\n> 引用")
        self.assertIn("<h3>見出し</h3>", html)      # 章タイトルが h1 なので 1 段下がる
        self.assertIn("&lt;tag&gt;", html)
        self.assertIn("&amp;", html)
        self.assertIn("<ul>", html)
        self.assertIn("<blockquote>", html)
        ET.fromstring(f"<root>{html}</root>")

    def test_inline(self):
        html = to_xhtml_body("**強調**と*斜体*と`コード`")
        self.assertIn("<strong>強調</strong>", html)
        self.assertIn("<em>斜体</em>", html)
        self.assertIn("<code>コード</code>", html)


if __name__ == "__main__":
    unittest.main()
