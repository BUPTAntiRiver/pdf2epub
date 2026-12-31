from __future__ import annotations

import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from unittest.mock import patch

import fitz

from pdf2epub.epub import write_epub
from pdf2epub.mineru import (
    _find_heading_position,
    _matches_section_title,
    _normalize_mineru_text,
    _raster_stroke_density,
    _scanned_text_heading_level,
    _titles_related,
    _typographic_heading_level,
    build_book,
)


def _middle_json() -> dict:
    def text(value: str, **extra) -> dict:
        return {"type": "text", "content": [{"type": "text", "content": value}], **extra}

    return {
        "pages": [
            {
                "page_idx": 0,
                "blocks": [
                    {
                        "type": "header",
                        "content": [{"type": "text", "content": "测试书"}],
                    },
                    {
                        "type": "paragraph_title",
                        "level": 2,
                        "content": [{"type": "text", "content": "第一章"}],
                    },
                    text("第一段没有结束"),
                    {
                        "type": "page_footnote",
                        "content": [{"type": "text", "content": "1 第一条注释"}],
                    },
                    {
                        "type": "page_number",
                        "content": [{"type": "text", "content": "1"}],
                    },
                ],
            },
            {
                "page_idx": 1,
                "blocks": [
                    text("继续。", continues_prev=True),
                    text("第二段。"),
                    {
                        "type": "page_footnote",
                        "content": [{"type": "text", "content": "2 第二条注释"}],
                    },
                ],
            },
            {
                "page_idx": 2,
                "blocks": [
                    {
                        "type": "paragraph_title",
                        "level": 2,
                        "content": [{"type": "text", "content": "第二章"}],
                    },
                    text("第三段。"),
                ],
            },
        ]
    }


def _pdf_with_outline(path: Path) -> None:
    doc = fitz.open()
    for _ in range(3):
        page = doc.new_page(width=400, height=600)
        page.insert_text((40, 80), "test", fontsize=10)
    doc.set_toc([[1, "第一章", 1], [1, "第二章", 3]])
    doc.save(path)
    doc.close()


def _pdf_with_nested_outline(path: Path) -> None:
    doc = fitz.open()
    for _ in range(4):
        doc.new_page(width=400, height=600)
    doc.set_toc(
        [
            [1, "第一部分", 1],
            [2, "第一章", 2],
            [3, "第一节", 2],
            [3, "第二节", 3],
            [2, "第二章", 4],
        ]
    )
    doc.save(path)
    doc.close()


class MinerUTests(unittest.TestCase):
    def test_text_normalization(self) -> None:
        self.assertEqual(_normalize_mineru_text("LauraMulvey"), "Laura Mulvey")
        self.assertEqual(_normalize_mineru_text("TheMirror"), "The Mirror")
        self.assertEqual(_normalize_mineru_text("中文:测试"), "中文：测试")

    def test_ocr_title_variant_is_related_without_losing_subheadings(self) -> None:
        self.assertTrue(
            _titles_related(
                "第一部分 山川有多高？河流有多长？",
                "第一部分 山有多高？河流有多长？",
            )
        )
        self.assertFalse(_titles_related("上篇 江河入海", "下篇 山谷回声"))
        blocks = [
            (
                0,
                {
                    "type": "text",
                    "content": [
                        {
                            "type": "text",
                            "content": "第一部分 山川有多高？河流有多长？",
                        }
                    ],
                },
            )
        ]
        self.assertEqual(
            _find_heading_position(
                blocks,
                0,
                "第一部分 山有多高？河流有多长？",
            ),
            0,
        )

    def test_heading_levels_follow_source_typography(self) -> None:
        title_height = 0.031
        large = {
            "type": "paragraph_title",
            "level": 2,
            "bbox": [0.1, 0.1, 0.4, 0.124],
        }
        small = {**large, "bbox": [0.1, 0.1, 0.4, 0.119]}

        self.assertEqual(_typographic_heading_level(large, title_height), 2)
        self.assertEqual(_typographic_heading_level(small, title_height), 3)
        self.assertTrue(_matches_section_title("城市与记忆", ("城市与记忆",)))
        with patch("pdf2epub.mineru._looks_like_scanned_bold_heading", return_value=True):
            self.assertEqual(
                _scanned_text_heading_level(
                    Path("book.pdf"),
                    0,
                    {**small, "type": "text"},
                    "为什么会有回声？",
                    title_height,
                ),
                3,
            )

    def test_raster_measure_distinguishes_bold_from_regular_text(self) -> None:
        def density(fontname: str) -> tuple[float, float]:
            doc = fitz.open()
            page = doc.new_page(width=400, height=100)
            page.insert_text((20, 50), "BOLD HEADING", fontsize=12, fontname=fontname)
            return _raster_stroke_density(page, [0.045, 0.35, 0.45, 0.55])

        regular_ink, regular_core = density("helv")
        bold_ink, bold_core = density("hebo")
        self.assertGreater(bold_ink, regular_ink)
        self.assertGreater(bold_core, regular_core)

    def test_nested_outline_keeps_subsections_inside_chapters(self) -> None:
        def text(value: str) -> dict:
            return {"type": "text", "content": [{"type": "text", "content": value}]}

        def title(value: str, level: int) -> dict:
            return {**text(value), "type": "paragraph_title", "level": level}

        with tempfile.TemporaryDirectory() as temp_dir:
            pdf = Path(temp_dir) / "nested.pdf"
            _pdf_with_nested_outline(pdf)
            middle = {
                "pages": [
                    {"page_idx": 0, "blocks": [text("开篇正文")]},
                    {
                        "page_idx": 1,
                        "blocks": [
                            title("第一章", 2),
                            title("第一节", 3),
                            text("第一章正文"),
                        ],
                    },
                    {
                        "page_idx": 2,
                        "blocks": [title("第二节", 3), text("第一节续文")],
                    },
                    {
                        "page_idx": 3,
                        "blocks": [title("第二章", 2), text("第二章正文")],
                    },
                ]
            }

            book = build_book(middle, pdf_path=pdf, title="测试书", author="作者")

            self.assertEqual(
                [chapter.title for chapter in book.chapters],
                ["第一部分", "第一章", "第二章"],
            )
            chapter = book.chapters[1]
            self.assertEqual(
                [block.text for block in chapter.blocks if block.kind == "heading"],
                ["第一节", "第二节"],
            )
            self.assertEqual(
                [block.text for block in chapter.blocks if block.kind == "paragraph"],
                ["第一章正文", "第一节续文"],
            )

    def test_build_book_from_middle_json(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            pdf = Path(temp_dir) / "book.pdf"
            _pdf_with_outline(pdf)
            book = build_book(
                _middle_json(),
                pdf_path=pdf,
                title="测试书",
                author="测试作者",
                language="zh-CN",
            )
            self.assertEqual([chapter.title for chapter in book.chapters], ["第一章", "第二章"])
            first = book.chapters[0]
            paragraphs = [
                block
                for block in first.blocks
                if block.kind == "paragraph" and not block.is_footnote
            ]
            self.assertEqual(paragraphs[0].text, "第一段没有结束继续。")
            self.assertEqual(paragraphs[1].text, "第二段。")
            notes_heading = next(
                block
                for block in first.blocks
                if block.kind == "heading" and block.text == "注释"
            )
            self.assertLess(first.blocks.index(notes_heading), len(first.blocks) - 1)
            notes = [block for block in first.blocks if block.is_footnote]
            self.assertEqual(len(notes), 2)
            self.assertEqual(
                [note.note_number for note in notes],
                [1, 2],
            )
            self.assertEqual(len({note.note_id for note in notes}), 2)

            output = Path(temp_dir) / "book.epub"
            write_epub(book, output)
            with zipfile.ZipFile(output) as archive:
                for name in archive.namelist():
                    if name.endswith((".xml", ".opf", ".xhtml", ".ncx")):
                        ET.fromstring(archive.read(name))
                self.assertIn("第一章", archive.read("OEBPS/nav.xhtml").decode("utf-8"))
                chapter = archive.read("OEBPS/chapter-001.xhtml").decode("utf-8")
                self.assertIn('class="footnote"', chapter)
                self.assertIn('epub:type="footnote"', chapter)
                self.assertIn('id="fn-p1-1"', chapter)
                self.assertNotIn('class="note-link"', chapter)
                self.assertIn("第一段没有结束继续。", chapter)
                ids = set(re.findall(r'id="([^"]+)"', chapter))
                hrefs = set(re.findall(r'href="#([^"]+)"', chapter))
                self.assertTrue(hrefs.issubset(ids), hrefs - ids)

    def test_inline_note_reference(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            pdf = Path(temp_dir) / "book.pdf"
            _pdf_with_outline(pdf)
            middle = {
                "pages": [
                    {
                        "page_idx": 0,
                        "blocks": [
                            {
                                "type": "paragraph_title",
                                "level": 2,
                                "content": [{"type": "text", "content": "第一章"}],
                            },
                            {
                                "type": "text",
                                "content": [{"type": "text", "content": "正文内容1。"}],
                            },
                            {
                                "type": "page_footnote",
                                "content": [{"type": "text", "content": "1 注释内容。"}],
                            },
                        ],
                    }
                ]
            }
            book = build_book(
                middle,
                pdf_path=pdf,
                title="测试书",
                author="作者",
            )
            output = Path(temp_dir) / "book.epub"
            write_epub(book, output)
            with zipfile.ZipFile(output) as archive:
                chapter = archive.read("OEBPS/chapter-001.xhtml").decode("utf-8")
            self.assertIn('class="fn-ref"', chapter)
            self.assertIn('href="#fn-p1-1"', chapter)
            self.assertIn('id="fnref-fn-p1-1"', chapter)
            self.assertIn('id="fn-p1-1"', chapter)
            self.assertIn('href="#fnref-fn-p1-1"', chapter)

    def test_circled_note_markers_use_uniform_numbering(self) -> None:
        def text(value: str) -> dict:
            return {"type": "text", "content": [{"type": "text", "content": value}]}

        def footnote(value: str) -> dict:
            return {
                "type": "page_footnote",
                "content": [{"type": "text", "content": value}],
            }

        with tempfile.TemporaryDirectory() as temp_dir:
            pdf = Path(temp_dir) / "book.pdf"
            _pdf_with_outline(pdf)
            middle = {
                "pages": [
                    {
                        "page_idx": 0,
                        "blocks": [
                            {
                                "type": "paragraph_title",
                                "level": 2,
                                "content": [{"type": "text", "content": "第一章"}],
                            },
                            text("第一段正文①。"),
                            footnote("①第一条注释。"),
                        ],
                    },
                    {
                        "page_idx": 1,
                        "blocks": [
                            {**text("第二段正文①。"), "continues_prev": True},
                            footnote("①第二条注释。"),
                        ],
                    },
                ]
            }

            book = build_book(middle, pdf_path=pdf, title="测试书", author="作者")
            chapter = book.chapters[0]
            notes = [block for block in chapter.blocks if block.is_footnote]

            self.assertEqual([note.note_number for note in notes], [1, 2])
            self.assertEqual(
                [note.text for note in notes], ["第一条注释。", "第二条注释。"]
            )
            self.assertTrue(all(note.backlink for note in notes))

            output = Path(temp_dir) / "book.epub"
            write_epub(book, output)
            with zipfile.ZipFile(output) as archive:
                chapter = archive.read("OEBPS/chapter-001.xhtml").decode("utf-8")

            self.assertEqual(chapter.count('class="fn-ref"'), 2)
            self.assertIn('href="#fn-p1-1"', chapter)
            self.assertIn('href="#fn-p2-1"', chapter)
            self.assertIn('class="fn-num" href="#fnref-fn-p1-1"', chapter)
            self.assertIn('aria-label="返回正文">1</a> 第一条注释。', chapter)
            self.assertIn('aria-label="返回正文">2</a> 第二条注释。', chapter)
            self.assertNotIn("①", chapter)

    def test_merged_circled_footnotes_are_split_and_unified(self) -> None:
        def text(value: str) -> dict:
            return {"type": "text", "content": [{"type": "text", "content": value}]}

        with tempfile.TemporaryDirectory() as temp_dir:
            pdf = Path(temp_dir) / "book.pdf"
            _pdf_with_outline(pdf)
            middle = {
                "pages": [
                    {
                        "page_idx": 0,
                        "blocks": [
                            {
                                "type": "paragraph_title",
                                "level": 2,
                                "content": [{"type": "text", "content": "第一章"}],
                            },
                            text("先有第一种观点①，后有第二种观点②。"),
                            {
                                "type": "page_footnote",
                                "content": [
                                    {
                                        "type": "text",
                                        "content": "①第一条注释。②第二条注释。",
                                    }
                                ],
                            },
                        ],
                    }
                ]
            }

            book = build_book(middle, pdf_path=pdf, title="测试书", author="作者")
            chapter = book.chapters[0]
            notes = [block for block in chapter.blocks if block.is_footnote]

            self.assertEqual([note.note_number for note in notes], [1, 2])
            self.assertEqual(
                [note.text for note in notes], ["第一条注释。", "第二条注释。"]
            )
            output = Path(temp_dir) / "book.epub"
            write_epub(book, output)
            with zipfile.ZipFile(output) as archive:
                rendered = archive.read("OEBPS/chapter-001.xhtml").decode("utf-8")
            self.assertEqual(rendered.count('class="fn-ref"'), 2)
            self.assertNotIn("①", rendered)
            self.assertNotIn("②", rendered)


if __name__ == "__main__":
    unittest.main()
