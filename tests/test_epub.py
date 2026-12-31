from __future__ import annotations

import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from pdf2epub.epub import write_epub
from pdf2epub.model import Book, Chapter, TextBlock


class EpubWriterTests(unittest.TestCase):
    def _book(self, title: str, author: str = "作者") -> Book:
        return Book(
            title=title,
            author=author,
            language="zh-CN",
            chapters=[
                Chapter(
                    title="第一章 <起点> & \"测试\"",
                    blocks=[
                        TextBlock(kind="paragraph", text="正文 <script>alert('x')</script> & 中文。"),
                        TextBlock(kind="heading", level=2, text="小节 & <测试>"),
                        TextBlock(kind="list", text="- 条目一"),
                    ],
                    start_page=3,
                    end_page=4,
                )
            ],
            source_path=Path("demo.pdf"),
            identifier="urn:uuid:00000000-0000-0000-0000-000000000000",
            generated_at="2026-01-01T00:00:00Z",
        )

    def test_epub_structure_and_escaping(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "out.epub"
            write_epub(self._book("书名 & <测试>"), output)
            self.assertTrue(output.is_file())
            self.assertEqual(output.stat().st_mode & 0o777, 0o644)

            with zipfile.ZipFile(output) as archive:
                infos = archive.infolist()
                self.assertEqual(infos[0].filename, "mimetype")
                self.assertEqual(infos[0].compress_type, zipfile.ZIP_STORED)
                self.assertEqual(archive.read("mimetype"), b"application/epub+zip")

                names = archive.namelist()
                self.assertIn("META-INF/container.xml", names)
                self.assertIn("OEBPS/content.opf", names)
                self.assertIn("OEBPS/nav.xhtml", names)
                self.assertIn("OEBPS/toc.ncx", names)
                self.assertIn("OEBPS/titlepage.xhtml", names)
                self.assertIn("OEBPS/chapter-001.xhtml", names)

                for name in names:
                    if name.endswith((".xml", ".opf", ".xhtml", ".ncx")):
                        ET.fromstring(archive.read(name))

                chapter = archive.read("OEBPS/chapter-001.xhtml").decode("utf-8")
                self.assertIn("&lt;script&gt;", chapter)
                self.assertNotIn("<script>", chapter)
                self.assertIn("&amp;", chapter)
                self.assertIn('class="list"', chapter)
                self.assertIn("<h2>小节 &amp; &lt;测试&gt;</h2>", chapter)

                nav = archive.read("OEBPS/nav.xhtml").decode("utf-8")
                self.assertIn("第一章 &lt;起点&gt; &amp; \"测试\"", nav)

    def test_title_only_part_divider(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "out.epub"
            book = self._book("书名")
            book.chapters.insert(
                0,
                Chapter(
                    title="关键思想",
                    blocks=[],
                    start_page=2,
                    end_page=2,
                    source="outline",
                ),
            )
            write_epub(book, output)
            with zipfile.ZipFile(output) as archive:
                nav = archive.read("OEBPS/nav.xhtml").decode("utf-8")
                self.assertIn("关键思想", nav)
                divider = archive.read("OEBPS/chapter-001.xhtml").decode("utf-8")
                self.assertIn("<h1>关键思想</h1>", divider)
                self.assertIn("chapter-002.xhtml", nav)

    def test_custom_css_is_appended(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "out.epub"
            book = self._book("书名")
            book.css_extra = "p { color: #123456; }"
            write_epub(book, output)
            with zipfile.ZipFile(output) as archive:
                css = archive.read("OEBPS/styles.css").decode("utf-8")
            self.assertIn("/* User styles */", css)
            self.assertIn("p { color: #123456; }", css)


if __name__ == "__main__":
    unittest.main()
