from __future__ import annotations

import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import fitz

from pdf2epub.cli import main
from pdf2epub.convert import ConversionOptions, OutputExistsError, convert_pdf
from pdf2epub.extract import Pdf2EpubError

ROOT = Path(__file__).resolve().parents[1]


def _load_demo_module():
    path = ROOT / "examples" / "make_demo.py"
    spec = importlib.util.spec_from_file_location("pdf2epub_make_demo", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _epub_text(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        parts = []
        for name in archive.namelist():
            if name.startswith("OEBPS/chapter-") or name.endswith("titlepage.xhtml"):
                raw = archive.read(name).decode("utf-8")
                parts.append(raw)
        import re

        return re.sub(r"<[^>]+>", " ", "\n".join(parts))


def _chapter_text(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        parts = [
            archive.read(name).decode("utf-8")
            for name in archive.namelist()
            if name.startswith("OEBPS/chapter-")
        ]
    import re

    return re.sub(r"<[^>]+>", " ", "\n".join(parts))


def _build_english_pdf(path: Path) -> None:
    doc = fitz.open()

    def new_page() -> fitz.Page:
        return doc.new_page(width=420, height=595)

    page = new_page()
    page.insert_textbox(fitz.Rect(40, 180, 380, 240), "The Quiet Page", fontsize=30, align=1)
    page.insert_textbox(fitz.Rect(40, 250, 380, 280), "A short book", fontsize=13, align=1)
    page.insert_textbox(fitz.Rect(40, 400, 380, 430), "By A. Writer", fontsize=12, align=1)

    page = new_page()
    page.insert_textbox(
        fitz.Rect(40, 80, 380, 400),
        "Copyright 2026 by A. Writer\nAll rights reserved.\n"
        "ISBN 978-1-234-56789-0\nPublished by Example Press\nPrice: $19.99",
        fontsize=10,
    )

    page = new_page()
    page.insert_textbox(fitz.Rect(40, 60, 380, 100), "Contents", fontsize=24, align=1)
    page.insert_textbox(
        fitz.Rect(50, 130, 370, 300),
        "Chapter One ........ 4\nChapter Two ........ 6\nAfterword ........ 8",
        fontsize=11,
    )

    for number in (4, 5):
        page = new_page()
        page.insert_textbox(fitz.Rect(40, 14, 380, 36), "The Quiet Page", fontsize=8)
        page.insert_textbox(fitz.Rect(180, 560, 240, 585), str(number), fontsize=8, align=1)
        if number == 4:
            page.insert_textbox(fitz.Rect(40, 80, 380, 130), "Chapter One", fontsize=22, align=1)
            page.insert_textbox(
                fitz.Rect(40, 150, 380, 500),
                "The morning arrived quietly. Anna opened the window and listened to the city.\n\n"
                "She had been reading the same book for years, and every time it seemed to say "
                "something different. Words, she thought, are like rooms: you enter one and find "
                "another door.\n\n"
                "She wrote a single sentence in her notebook, then crossed it out.",
                fontsize=11,
            )
        else:
            page.insert_textbox(
                fitz.Rect(40, 100, 380, 500),
                "Later that day, she walked to the river. The water carried the reflection of the "
                "bridge, and for a moment the bridge looked like a sentence that had lost its verb.",
                fontsize=11,
            )

    page = new_page()
    page.insert_textbox(fitz.Rect(40, 14, 380, 36), "The Quiet Page", fontsize=8)
    page.insert_textbox(fitz.Rect(180, 560, 240, 585), "6", fontsize=8, align=1)
    page.insert_textbox(fitz.Rect(40, 80, 380, 120), "Chapter Two", fontsize=22, align=1)
    page.insert_textbox(
        fitz.Rect(40, 150, 380, 500),
        "The second chapter begins with a list:\n\n"
        "- a blue notebook\n- a borrowed pen\n- the sound of rain on a metal roof",
        fontsize=11,
    )

    page = new_page()
    page.insert_textbox(fitz.Rect(40, 14, 380, 36), "The Quiet Page", fontsize=8)
    page.insert_textbox(fitz.Rect(180, 560, 240, 585), "8", fontsize=8, align=1)
    page.insert_textbox(fitz.Rect(40, 80, 380, 120), "Afterword", fontsize=22, align=1)
    page.insert_textbox(
        fitz.Rect(40, 150, 380, 450),
        "This book began as a note in the margin. It ends as a page of its own.",
        fontsize=11,
    )

    doc.set_metadata({"title": "The Quiet Page", "author": "A. Writer"})
    doc.save(path, garbage=4, deflate=True)
    doc.close()


class IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.temp_dir = Path(cls.temp.name)
        demo = _load_demo_module()
        cls.demo_pdf = cls.temp_dir / "demo.pdf"
        demo.build_pdf(cls.demo_pdf)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_demo_book_is_clean_and_structured(self) -> None:
        output = self.temp_dir / "demo.epub"
        result = convert_pdf(self.demo_pdf, output, options=ConversionOptions(overwrite=True))
        self.assertTrue(output.is_file())
        self.assertEqual(
            [chapter.title for chapter in result.book.chapters],
            ["前言", "第一章 起点", "第二章 分岔", "第三章 回声", "后记", "附录 一页资料"],
        )
        self.assertEqual(result.book.author, "林川")
        self.assertEqual(result.book.language, "zh-CN")
        self.assertEqual(result.document.page_count, 15)
        self.assertEqual(result.document.pages[0].page_class, "image")
        self.assertGreater(result.document.pages[0].image_ratio, 0.9)
        self.assertEqual(result.report["stats"]["page_classes"]["publication"], 3)
        self.assertEqual(result.report["stats"]["page_classes"]["toc"], 1)
        self.assertEqual(result.report["stats"]["ocr_pages"], [])
        self.assertGreater(result.report["stats"]["dropped_lines"].get("page_number", 0), 5)
        self.assertGreater(result.report["stats"]["dropped_lines"].get("running_header", 0), 5)

        text = _chapter_text(output)
        self.assertIn("文字的力量", _epub_text(output))
        self.assertIn("这本书想讨论一个简单的问题", text)
        self.assertIn("第一章 起点", text)
        self.assertIn("辞去了出版社的工作", text)
        self.assertIn("走过的路。", text)
        self.assertIn("左栏结束标记", text)
        self.assertIn("右栏结束标记", text)
        self.assertLess(text.find("左栏结束标记"), text.find("右栏结束标记"))
        for forbidden in ("ISBN", "定价", "版权所有", "某某出版社", "更多好书", "扫码"):
            self.assertNotIn(forbidden, text)
        self.assertNotIn("<img", text)
        self.assertNotIn("第 5 页", text)

        with zipfile.ZipFile(output) as archive:
            names = archive.namelist()
            self.assertEqual(archive.infolist()[0].filename, "mimetype")
            self.assertEqual(archive.infolist()[0].compress_type, zipfile.ZIP_STORED)
            self.assertEqual(archive.read("mimetype"), b"application/epub+zip")
            for name in names:
                if name.endswith((".xml", ".opf", ".xhtml", ".ncx")):
                    ET.fromstring(archive.read(name))
                if name.startswith("OEBPS/chapter-"):
                    self.assertNotIn(b"<img", archive.read(name))
            nav = archive.read("OEBPS/nav.xhtml").decode("utf-8")
            self.assertIn("第一章 起点", nav)
            titlepage = archive.read("OEBPS/titlepage.xhtml").decode("utf-8")
            self.assertIn("文字的力量", titlepage)
            self.assertNotIn("某某出版社", titlepage)

        if shutil.which("pandoc"):
            completed = subprocess.run(
                ["pandoc", str(output), "-t", "plain"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn("第一章 起点", completed.stdout)

    def test_heading_fallback_without_outline(self) -> None:
        source = self.temp_dir / "demo_no_outline.pdf"
        doc = fitz.open(self.demo_pdf)
        doc.set_toc([])
        doc.save(source, garbage=4, deflate=True)
        doc.close()

        output = self.temp_dir / "no_outline.epub"
        result = convert_pdf(source, output, options=ConversionOptions(overwrite=True))
        titles = [chapter.title for chapter in result.book.chapters]
        self.assertEqual(
            titles,
            ["前言", "第一章 起点", "第二章 分岔", "第三章 回声", "后记", "附录 一页资料"],
        )
        self.assertNotIn("林川", titles)
        self.assertEqual(result.book.chapters[0].title, "前言")

    def test_title_inference_without_metadata(self) -> None:
        source = self.temp_dir / "no_metadata.pdf"
        doc = fitz.open(self.demo_pdf)
        doc.set_metadata({"title": "", "author": ""})
        doc.save(source, garbage=4, deflate=True)
        doc.close()
        result = convert_pdf(
            source,
            self.temp_dir / "no_metadata.epub",
            options=ConversionOptions(overwrite=True),
        )
        self.assertEqual(result.book.title, "文字的力量")
        self.assertEqual(result.book.author, "")

    def test_refuses_to_overwrite_input(self) -> None:
        with self.assertRaises(Pdf2EpubError):
            convert_pdf(
                self.demo_pdf,
                self.demo_pdf,
                options=ConversionOptions(overwrite=True),
            )

    def test_english_book(self) -> None:
        source = self.temp_dir / "english.pdf"
        _build_english_pdf(source)
        output = self.temp_dir / "english.epub"
        result = convert_pdf(source, output, options=ConversionOptions(overwrite=True))
        self.assertEqual(result.book.language, "en")
        self.assertEqual(
            [chapter.title for chapter in result.book.chapters],
            ["Chapter One", "Chapter Two", "Afterword"],
        )
        text = _chapter_text(output)
        self.assertIn("The morning arrived quietly", text)
        self.assertIn("- a blue notebook", text)
        self.assertIn("- a borrowed pen", text)
        with zipfile.ZipFile(output) as archive:
            chapter = archive.read("OEBPS/chapter-001.xhtml").decode("utf-8")
            self.assertIn('body class="lang-en"', chapter)
            opf = archive.read("OEBPS/content.opf").decode("utf-8")
            self.assertIn("<dc:language>en</dc:language>", opf)

    def test_keep_publication_info(self) -> None:
        output = self.temp_dir / "keep.epub"
        result = convert_pdf(
            self.demo_pdf,
            output,
            options=ConversionOptions(overwrite=True, keep_publication_info=True),
        )
        text = _chapter_text(output)
        self.assertIn("ISBN", text)
        self.assertIn("定价", text)
        self.assertGreater(result.report["stats"]["page_classes"].get("publication", 0), 0)

    def test_dry_run_and_overwrite_guard(self) -> None:
        output = self.temp_dir / "dry.epub"
        result = convert_pdf(
            self.demo_pdf,
            output,
            options=ConversionOptions(dry_run=True, overwrite=False),
        )
        self.assertIsNone(result.output_path)
        self.assertFalse(output.exists())
        self.assertIsNone(result.report["output"])

        blocking = self.temp_dir / "blocking.epub"
        blocking.write_bytes(b"not an epub")
        with self.assertRaises(OutputExistsError):
            convert_pdf(self.demo_pdf, blocking, options=ConversionOptions(overwrite=False))

    def test_cli_end_to_end_and_report_default_name(self) -> None:
        output = self.temp_dir / "cli.epub"
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = main(
                [
                    str(self.demo_pdf),
                    "-o",
                    str(output),
                    "--quiet",
                    "--overwrite",
                    "--report",
                ]
            )
        self.assertEqual(code, 0)
        self.assertTrue(output.is_file())
        self.assertTrue((self.temp_dir / "cli.report.json").exists())

    def test_cli_version(self) -> None:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as raised:
                main(["--version"])
        self.assertEqual(raised.exception.code, 0)

    @unittest.skipUnless(
        os.environ.get("PDF2EPUB_TEST_OCR") == "1" and shutil.which("tesseract"),
        "set PDF2EPUB_TEST_OCR=1 to run the Tesseract integration test",
    )
    def test_ocr_scanned_page(self) -> None:
        source_pdf = fitz.open(self.demo_pdf)
        page = source_pdf[5]
        pixmap = page.get_pixmap(dpi=300, colorspace=fitz.csGRAY, alpha=False)
        image_path = self.temp_dir / "scan.png"
        pixmap.save(image_path)
        source_pdf.close()

        scan_pdf = fitz.open()
        scan_page = scan_pdf.new_page(width=420, height=595)
        scan_page.insert_image(scan_page.rect, filename=str(image_path))
        scan_path = self.temp_dir / "scan.pdf"
        scan_pdf.set_metadata({"title": "扫描测试", "author": "测试"})
        scan_pdf.save(scan_path)
        scan_pdf.close()

        output = self.temp_dir / "scan.epub"
        result = convert_pdf(
            scan_path,
            output,
            options=ConversionOptions(
                overwrite=True,
                ocr_mode="always",
                ocr_language="chi_sim+eng",
                ocr_psm=4,
            ),
        )
        self.assertEqual(result.document.ocr_pages, [1])
        text = _chapter_text(output)
        self.assertIn("第一章", text)
        self.assertIn("林川", text)


if __name__ == "__main__":
    unittest.main()
