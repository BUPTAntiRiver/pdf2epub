from __future__ import annotations

import unittest

from pdf2epub.clean import looks_like_chapter_title
from pdf2epub.textutil import (
    ends_sentence,
    format_heading,
    guess_language,
    is_boilerplate_line,
    is_page_number,
    is_toc_entry,
    join_lines,
    normalize_for_match,
    normalize_ocr_text,
    normalize_text,
    strip_publication_tail,
    smart_join,
)


class TextUtilTests(unittest.TestCase):
    def test_normalize_invisible_and_ideographic_space(self) -> None:
        self.assertEqual(normalize_text("中\u3000文\u200b"), "中 文")
        self.assertEqual(normalize_text("soft\u00adhyphen"), "softhyphen")

    def test_cjk_line_join_has_no_space(self) -> None:
        self.assertEqual(smart_join("这是第一行", "第二行"), "这是第一行第二行")
        self.assertEqual(join_lines(["这是第一行", "第二行。"]), "这是第一行第二行。")

    def test_english_line_join_has_space(self) -> None:
        self.assertEqual(smart_join("the quick", "brown fox"), "the quick brown fox")

    def test_hyphenation(self) -> None:
        self.assertEqual(smart_join("informa-", "tion"), "information")
        self.assertEqual(smart_join("well-", "known"), "well-known")

    def test_cjk_closing_quote_and_punctuation_join(self) -> None:
        self.assertEqual(
            smart_join("他说：“走吧。”", "他转身离开。"),
            "他说：“走吧。”他转身离开。",
        )
        self.assertEqual(smart_join("中文", "（续）"), "中文（续）")
        self.assertEqual(smart_join("He said.", "中文"), "He said. 中文")

    def test_strip_publication_tail(self) -> None:
        text = (
            "正文最后一句。 Jacques Lacan,by Sean Homer,ISBN:0-415-25617-9 "
            "All Rights Reserved. Authorised translation from the English edition."
        )
        self.assertEqual(strip_publication_tail(text), "正文最后一句。")
        self.assertEqual(
            strip_publication_tail("正常正文，提到 ISBN 只是举例。"),
            "正常正文，提到 ISBN 只是举例。",
        )

    def test_ocr_punctuation_and_name_dots(self) -> None:
        self.assertEqual(
            normalize_ocr_text("雅克 . 拉 康 , 1901 年"),
            "雅克·拉康，1901 年",
        )
        self.assertEqual(normalize_ocr_text("为 什么 是 拉 康 ?"), "为什么是拉康？")

    def test_sentence_end_with_closing_quote(self) -> None:
        self.assertTrue(ends_sentence("他说：“走吧。”"))
        self.assertTrue(ends_sentence("It is over."))
        self.assertFalse(ends_sentence("这是一个没有结束的句子"))

    def test_page_numbers(self) -> None:
        for value in ("12", "— 12 —", "第 12 页", "第 3 页 共 300 页", "Page 8 of 30", "8 / 30"):
            self.assertTrue(is_page_number(value), value)
        self.assertFalse(is_page_number("2026 年 1 月"))

    def test_boilerplate(self) -> None:
        for value in (
            "ISBN 978-7-123-45678-9",
            "All rights reserved.",
            "版权所有 侵权必究",
            "定价：49.80 元",
            "责任编辑：张三",
            "https://example.com/book",
            "扫码关注公众号",
        ):
            self.assertTrue(is_boilerplate_line(value), value)
        self.assertFalse(is_boilerplate_line("他毕业后进入一家出版社工作。"))
        self.assertFalse(is_boilerplate_line("版权所有是法律赋予作者的权利。"))

    def test_toc_entry(self) -> None:
        self.assertTrue(is_toc_entry("第一章 起点 ............ 12"))
        self.assertTrue(is_toc_entry("Chapter One .... 12"))
        self.assertFalse(is_toc_entry("这是一段普通正文。"))

    def test_clean_metadata_title_with_latin_suffix(self) -> None:
        from pdf2epub.textutil import clean_title

        self.assertEqual(clean_title("示例书=example title"), "示例书")

    def test_format_heading(self) -> None:
        self.assertEqual(format_heading("第一章起点"), "第一章 起点")
        self.assertEqual(format_heading("附录一页资料"), "附录 一页资料")
        self.assertEqual(format_heading("第一章 起点"), "第一章 起点")
        self.assertEqual(format_heading("第一部分实有多真？"), "第一部分 实有多真？")
        self.assertEqual(format_heading("第一部分 实有多真？"), "第一部分 实有多真？")

    def test_guess_language(self) -> None:
        self.assertEqual(guess_language("这是一本中文书。"), "zh-CN")
        self.assertEqual(guess_language("This is an English book."), "en")
        self.assertEqual(guess_language("これは日本語の本です。"), "ja")

    def test_single_character_preface_heading(self) -> None:
        self.assertTrue(looks_like_chapter_title("序"))
        self.assertTrue(looks_like_chapter_title("序：为什么要写这本书"))

    def test_match_key_normalizes_page_numbers(self) -> None:
        self.assertEqual(
            normalize_for_match("第一章 起点 | 12"),
            normalize_for_match("第一章起点 | 15"),
        )


if __name__ == "__main__":
    unittest.main()
