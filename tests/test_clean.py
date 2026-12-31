from __future__ import annotations

import unittest
from pathlib import Path

from pdf2epub.clean import _classify_heading, apply_outline_page_classes
from pdf2epub.model import TextBlock
from pdf2epub.structure import (
    _clean_body_blocks,
    _merge_page_spanning_paragraphs,
    _merge_subtitle,
)
from pdf2epub.extract import _should_ocr
from pdf2epub.model import Document, OutlineEntry, Page


class OcrDecisionTests(unittest.TestCase):
    def test_auto_ocr_skips_full_page_cover_at_edges(self) -> None:
        page = Page(index=0, width=100, height=100, image_ratio=1.0)
        self.assertFalse(_should_ocr(page, 0, "auto", edge_page=True))
        self.assertTrue(_should_ocr(page, 0, "auto", edge_page=False))
        self.assertTrue(_should_ocr(page, 0, "always", edge_page=True))

    def test_auto_ocr_requires_an_image(self) -> None:
        page = Page(index=5, width=100, height=100, image_ratio=0.1)
        self.assertFalse(_should_ocr(page, 0, "auto"))


class ParagraphMergeTests(unittest.TestCase):
    def test_body_fragments_across_pages_merge(self) -> None:
        blocks = [
            TextBlock(kind="paragraph", text="前半句没有结束", page_index=1, size=10.0),
            TextBlock(kind="paragraph", text="后半句。", page_index=2, size=12.0),
        ]
        merged = _merge_page_spanning_paragraphs(blocks, body_size=11.0)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].text, "前半句没有结束后半句。")

    def test_footnote_does_not_merge_into_body(self) -> None:
        blocks = [
            TextBlock(kind="paragraph", text="正文没有结束", page_index=1, size=10.0),
            TextBlock(kind="paragraph", text="脚注内容", page_index=1, size=7.0),
        ]
        merged = _merge_page_spanning_paragraphs(blocks, body_size=11.0)
        self.assertEqual(len(merged), 2)

    def test_parenthetical_list_continuation_merges(self) -> None:
        blocks = [
            TextBlock(kind="paragraph", text="例如这部作品", page_index=1, size=10.0),
            TextBlock(kind="list", text="(1975) 出版。", page_index=1, size=11.0),
        ]
        merged = _merge_page_spanning_paragraphs(blocks, body_size=11.0)
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0].text, "例如这部作品 (1975) 出版。")

    def test_list_after_colon_does_not_merge(self) -> None:
        blocks = [
            TextBlock(kind="paragraph", text="作品包括：", page_index=1, size=10.0),
            TextBlock(kind="list", text="(1975) 出版。", page_index=1, size=11.0),
        ]
        merged = _merge_page_spanning_paragraphs(blocks, body_size=11.0)
        self.assertEqual(len(merged), 2)

    def test_notes_heading_is_idempotent(self) -> None:
        blocks = [
            TextBlock(kind="paragraph", text="正文。", page_index=1, size=10.0),
            TextBlock(
                kind="paragraph",
                text="译者注",
                page_index=1,
                size=8.0,
                is_footnote=True,
            ),
        ]
        once = _clean_body_blocks(blocks, chapter_title="章节", body_size=10.0)
        twice = _clean_body_blocks(once, chapter_title="章节", body_size=10.0)
        self.assertEqual(
            sum(1 for block in twice if block.kind == "heading" and block.text == "注释"),
            1,
        )

    def test_sentence_end_blocks_do_not_merge(self) -> None:
        blocks = [
            TextBlock(kind="paragraph", text="一句话。", page_index=1, size=10.0),
            TextBlock(kind="paragraph", text="下一段。", page_index=1, size=10.0),
        ]
        merged = _merge_page_spanning_paragraphs(blocks, body_size=11.0)
        self.assertEqual(len(merged), 2)

    def test_short_section_heading_is_detected(self) -> None:
        metrics = {
            "text": "背景与影响",
            "char_count": 5,
            "line_count": 1,
            "max_size": 12.8,
            "bold": False,
            "centered": False,
        }
        self.assertEqual(_classify_heading(metrics, 11.0), 2)


class ChapterTitleTests(unittest.TestCase):
    def test_subtitle_already_in_outline_title_is_not_duplicated(self) -> None:
        body = [TextBlock(kind="heading", level=2, text="想象界", page_index=3)]
        title, merged = _merge_subtitle(
            "1 想象界",
            body,
            start_page=3,
            chapter_level=1,
        )
        self.assertEqual(title, "1 想象界")
        self.assertEqual(merged, body)
        self.assertEqual(_clean_body_blocks(body, chapter_title=title, body_size=10.0), [])


class OutlinePageClassTests(unittest.TestCase):
    def test_toc_and_index_pages_are_marked(self) -> None:
        pages = [
            Page(index=index, width=100, height=100, page_class="content")
            for index in range(6)
        ]
        document = Document(
            source_path=Path("book.pdf"),
            page_count=6,
            pages=pages,
            outline=[
                OutlineEntry(1, "书名", 0),
                OutlineEntry(1, "前言", 1),
                OutlineEntry(1, "目录", 2),
                OutlineEntry(1, "为什么是拉康？", 3),
                OutlineEntry(1, "索引", 4),
                OutlineEntry(1, "后记", 5),
            ],
        )
        apply_outline_page_classes(document)
        self.assertEqual(pages[0].page_class, "publication")
        self.assertEqual(pages[1].page_class, "content")
        self.assertEqual(pages[2].page_class, "toc")
        self.assertEqual(pages[3].page_class, "content")
        self.assertEqual(pages[4].page_class, "publication")
        self.assertEqual(pages[5].page_class, "content")


if __name__ == "__main__":
    unittest.main()
