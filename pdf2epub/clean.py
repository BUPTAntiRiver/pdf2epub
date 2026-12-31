"""Clean extracted lines and turn them into semantic text blocks."""

from __future__ import annotations

import math
import re
from collections import Counter

from .model import Document, GlyphLine, RawBlock, TextBlock
from .textutil import (
    ends_sentence,
    has_cjk,
    is_boilerplate_line,
    is_page_number,
    join_lines,
    looks_like_toc_page,
    normalize_for_match,
    normalize_text,
    starts_like_new_paragraph,
    strip_publication_tail,
    visible_chars,
)

_PUBLICATION_SIGNAL_RE = re.compile(
    r"(?:ISBN|ISSN|CIP|图书在版编目|版权所有|出版发行|出版社|出版公司|出版集团|"
    r"定价|印刷|开本|印张|版次|印次|书号|责任编辑|封面设计|责任校对|"
    r"地址\s*[:：]|邮编|电话\s*[:：]|网址|电子邮箱|扫码|二维码|关注公众号|"
    r"侵权必究|All\s+rights\s+reserved|arXiv)",
    re.IGNORECASE,
)
_STRONG_PUBLICATION_SIGNAL_RE = re.compile(
    r"(?:ISBN|ISSN|CIP|图书在版编目|版权所有|出版发行|定价|印刷|开本|印张|"
    r"版次|印次|书号|责任编辑|封面设计|责任校对|地址\s*[:：]|邮编|"
    r"电话\s*[:：]|电子邮箱|侵权必究|All\s+rights\s+reserved)",
    re.IGNORECASE,
)
_AD_SIGNAL_RE = re.compile(
    r"(?:扫码|二维码|关注公众号|更多好书|推荐阅读|新书推荐|购书|优惠|"
    r"折扣|包邮|天猫|京东|当当|微店|公众号)",
    re.IGNORECASE,
)

_CHAPTER_CN_RE = re.compile(
    r"^(?:第\s*[0-9零〇一二三四五六七八九十百千万两]+\s*[章节卷部篇回集]"
    r"|序章|楔子|前言|序言|自序|译序|推荐序|导读|导言|导论|绪论|引言"
    r"|后记|尾声|跋|附录|致谢|参考文献|注释|尾注|译后记|编后记"
    r"|写在前面|编者的话|译者的话|致读者|序(?:$|[\s：:]))"
)
_CHAPTER_EN_RE = re.compile(
    r"^(?:chapter|part|book)\s+(?:\d+|[ivxlcdm]+|one|two|three|four|five|six|"
    r"seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|"
    r"sixteen|seventeen|eighteen|nineteen|twenty)\b",
    re.IGNORECASE,
)
_FRONT_BACK_EN_RE = re.compile(
    r"^(?:prologue|preface|foreword|introduction|epilogue|afterword|"
    r"acknowledg(?:e)?ments?|appendix|bibliography|notes?|author'?s\s+note|"
    r"translator'?s\s+note)\b",
    re.IGNORECASE,
)
_SECTION_CN_RE = re.compile(r"^第\s*[0-9零〇一二三四五六七八九十百千万两]+\s*节")
_SECTION_NUMBER_RE = re.compile(r"^\d{1,2}(?:\.\d{1,2}){1,3}[\s、．.]")
_SECTION_CN_NUMBER_RE = re.compile(r"^[一二三四五六七八九十百千万零〇两]{1,4}[、.．]\s*")

_JUNK_HEADINGS = {
    "目录", "contents", "tableofcontents", "版权页", "版权",
    "copyrightpage", "copyright", "书名页", "书名", "titlepage", "封面", "cover", "封底",
    "backcover", "内容简介", "内容提要", "作者简介", "abouttheauthor",
    "索引", "index", "推荐语", "赞誉", "出版说明", "出版信息",
    "publishinginformation", "广告", "advertisement",
}


def _estimate_body_size_from_lines(pages, *, content_only: bool = False) -> float:
    """Estimate the main-text size from stable font-size clusters.

    Scanned books often have many footnote lines in a smaller size. A simple
    character-weighted median would mistake those footnotes for the body text.
    Cluster line sizes, discard tiny and display-title clusters, then prefer the
    largest eligible (i.e. larger-text) cluster.
    """
    sizes: list[float] = []
    for page in pages:
        if content_only and page.page_class != "content":
            continue
        for block in page.blocks:
            for line in block.lines:
                if line.char_count < 3 or line.size < 4 or line.size > 80:
                    continue
                sizes.append(line.size)
    if not sizes:
        return 11.0
    sizes.sort()

    clusters: list[list[float]] = [[sizes[0]]]
    for size in sizes[1:]:
        if size - clusters[-1][-1] > 1.0:
            clusters.append([size])
        else:
            clusters[-1].append(size)

    overall_median = sizes[len(sizes) // 2]
    minimum_lines = max(3, int(len(sizes) * 0.10))
    eligible = [
        cluster
        for cluster in clusters
        if len(cluster) >= minimum_lines
        and cluster[len(cluster) // 2] <= overall_median * 1.6
    ]
    if eligible:
        chosen = max(eligible, key=lambda cluster: cluster[len(cluster) // 2])
    else:
        chosen = max(clusters, key=len)
    return max(5.0, min(40.0, chosen[len(chosen) // 2]))


_KEEP_PUNCTUATION = "。！？；：、，…—·*"


def _is_meaningful_line(line: GlyphLine) -> bool:
    text = normalize_text(line.text)
    if not text:
        return False
    return any(
        char.isalnum() or has_cjk(char) or char in _KEEP_PUNCTUATION
        for char in text
    )


def _remove_noise_lines(
    document: Document,
    preliminary_body_size: float,
    keep_publication_info: bool,
) -> None:
    page_count = document.page_count
    margin_counts: Counter[str] = Counter()
    margin_pages: dict[str, set[int]] = {}
    body_counts: Counter[str] = Counter()
    body_pages: dict[str, set[int]] = {}

    for page in document.pages:
        for block in page.blocks:
            for line in block.lines:
                key = normalize_for_match(line.text)
                if not key:
                    continue
                if line.in_top_margin or line.in_bottom_margin:
                    margin_counts[key] += 1
                    margin_pages.setdefault(key, set()).add(page.index)
                else:
                    body_counts[key] += 1
                    body_pages.setdefault(key, set()).add(page.index)

    margin_threshold = 2 if page_count >= 2 else 1
    body_threshold = max(5, math.ceil(page_count * 0.3))

    for page in document.pages:
        page_heading_keys = {
            normalize_for_match(line.text)
            for block in page.blocks
            for line in block.lines
            if line.size >= preliminary_body_size * 1.32
            and line.char_count <= 90
        }
        rebuilt: list[RawBlock] = []
        for block in page.blocks:
            kept: list[GlyphLine] = []
            for line in block.lines:
                text = normalize_text(line.text)
                key = normalize_for_match(text)
                at_margin = line.in_top_margin or line.in_bottom_margin
                edge_side = (
                    line.x0 >= page.width * 0.84 or line.x1 <= page.width * 0.16
                )
                protected_heading = (
                    line.size >= preliminary_body_size * 1.32
                    and line.char_count <= 90
                )

                reason = ""
                if not _is_meaningful_line(line):
                    reason = "empty"
                elif not keep_publication_info and is_boilerplate_line(text):
                    reason = "publication_info"
                elif at_margin and is_page_number(text, allow_roman=True):
                    reason = "page_number"
                elif (
                    edge_side
                    and line.source == "ocr"
                    and is_page_number(text, allow_roman=True)
                ):
                    reason = "page_number"
                elif (
                    at_margin
                    and line.source == "ocr"
                    and line.char_count <= 8
                    and line.size < preliminary_body_size * 0.85
                    and not protected_heading
                ):
                    reason = "running_header"
                elif (
                    at_margin
                    and key in page_heading_keys
                    and line.size < preliminary_body_size * 1.2
                    and not protected_heading
                ):
                    reason = "running_header"
                elif (
                    at_margin
                    and key
                    and len(margin_pages.get(key, ())) >= margin_threshold
                    and len(key) <= 80
                    and not protected_heading
                ):
                    reason = "running_header"
                elif (
                    not keep_publication_info
                    and not at_margin
                    and key
                    and len(body_pages.get(key, ())) >= body_threshold
                    and line.char_count <= 24
                    and not protected_heading
                ):
                    reason = "watermark"

                if reason:
                    page.dropped.append((reason, text[:160]))
                else:
                    kept.append(line)
            if kept:
                new_block = RawBlock.from_lines(kept)
                new_block.column = block.column
                rebuilt.append(new_block)
        page.blocks = rebuilt


def _page_lines(page) -> list[str]:
    return [
        normalize_text(line.text)
        for block in page.blocks
        for line in block.lines
    ]


def _classify_page(page, keep_publication_info: bool) -> None:
    lines = _page_lines(page)
    if not any(_is_meaningful_line_text(line) for line in lines):
        page.page_class = "image" if page.image_ratio >= 0.25 else "blank"
        return

    if looks_like_toc_page(lines):
        page.page_class = "toc"
        return

    text_chars = sum(visible_chars(line) for line in lines)
    if page.image_ratio >= 0.55 and text_chars < 70:
        page.page_class = "image"
        return

    publication_signals = 0
    strong_signals = 0
    ad_signals = 0
    prose_chars = 0
    for block in page.blocks:
        block_text = block.text
        block_has_signal = False
        for line in block.lines:
            line_text = normalize_text(line.text)
            if _PUBLICATION_SIGNAL_RE.search(line_text):
                publication_signals += 1
                block_has_signal = True
            if _STRONG_PUBLICATION_SIGNAL_RE.search(line_text):
                strong_signals += 1
            if _AD_SIGNAL_RE.search(line_text):
                ad_signals += 1
                block_has_signal = True
        if not block_has_signal:
            prose_chars += block.char_count

    hard_publication = any(
        re.search(r"(?:图书在版编目|CIP\s*数据|版权所有\s*[·•]?\s*侵权必究)", line, re.I)
        for line in lines
    )
    if hard_publication and prose_chars < 500:
        page.page_class = "publication"
    elif strong_signals >= 2 and prose_chars < 180:
        page.page_class = "publication"
    elif publication_signals >= 4 and prose_chars < 120:
        page.page_class = "publication"
    elif ad_signals >= 2 and prose_chars < 180:
        page.page_class = "publication"
    else:
        page.page_class = "content"


def _is_meaningful_line_text(text: str) -> bool:
    return any(
        char.isalnum() or has_cjk(char) or char in _KEEP_PUNCTUATION
        for char in text
    )


def _page_segments(page, body_size: float) -> list[list[GlyphLine]]:
    """Rebuild paragraphs from lines, even when the PDF emits one block per line."""
    entries: list[tuple[int, GlyphLine]] = []
    for block in page.blocks:
        for line in sorted(block.lines, key=lambda item: (round(item.y0, 1), item.x0)):
            entries.append((block.column, line))
    if not entries:
        return []

    column_widths: dict[int, float] = {}
    column_lefts: dict[int, float] = {}
    for column in {column for column, _line in entries}:
        column_lines = [line for col, line in entries if col == column]
        widths = sorted(line.width for line in column_lines)
        column_widths[column] = widths[len(widths) // 2] if widths else page.width
        wide_lefts = [
            line.x0
            for line in column_lines
            if line.width >= page.width * 0.08
        ]
        column_lefts[column] = min(wide_lefts, default=page.width * 0.08)

    segments: list[list[GlyphLine]] = [[entries[0][1]]]
    previous_column = entries[0][0]
    previous = entries[0][1]
    for column, current in entries[1:]:
        gap = current.y0 - previous.y1
        size_jump = abs(current.size - previous.size) >= max(1.4, body_size * 0.18)
        content_left = column_lefts[column]
        column_width = max(1.0, column_widths[column])
        indent_start = (
            current.x0 > content_left + body_size * 1.0
            and ends_sentence(previous.text)
        )
        short_previous = (
            previous.width < column_width * 0.72
            and ends_sentence(previous.text)
            and current.x0 <= content_left + body_size * 0.7
        )
        bullet_start = starts_like_new_paragraph(current.text) and (
            current.x0 <= content_left + body_size * 2.2
        )
        large_gap = gap > max(4.0, body_size * 0.72)
        paragraph_boundary = (
            current.source == "ocr"
            and previous.source == "ocr"
            and current.block_index != previous.block_index
        )
        is_ocr = current.source == "ocr" and previous.source == "ocr"

        if (
            column != previous_column
            or size_jump
            or paragraph_boundary
            or bullet_start
            or large_gap
            or (not is_ocr and (indent_start or short_previous))
        ):
            segments.append([current])
        else:
            segments[-1].append(current)
        previous_column = column
        previous = current
    return [segment for segment in segments if segment]


def _segment_metrics(segment: list[GlyphLine], page_width: float) -> dict:
    text = join_lines([line.text for line in segment])
    total_chars = sum(max(1, line.char_count) for line in segment)
    size = sum(line.size * max(1, line.char_count) for line in segment) / max(1, total_chars)
    max_size = max(line.size for line in segment)
    bold = sum(
        line.char_count for line in segment if line.bold
    ) / max(1, sum(line.char_count for line in segment))
    x0 = min(line.x0 for line in segment)
    x1 = max(line.x1 for line in segment)
    centered = (
        abs((x0 + x1) / 2.0 - page_width / 2.0) <= page_width * 0.09
        and (x1 - x0) <= page_width * 0.8
    )
    return {
        "text": text,
        "size": size,
        "max_size": max_size,
        "bold": bold >= 0.6,
        "centered": centered,
        "line_count": len(segment),
        "char_count": visible_chars(text),
    }


def _is_junk_heading(text: str) -> bool:
    key = normalize_for_match(text)
    return key in _JUNK_HEADINGS


def is_junk_heading(text: str) -> bool:
    return _is_junk_heading(text)


def looks_like_chapter_title(text: str) -> bool:
    text = normalize_text(text)
    return bool(_CHAPTER_CN_RE.match(text) or _CHAPTER_EN_RE.match(text))


def looks_like_section_title(text: str) -> bool:
    text = normalize_text(text)
    return bool(
        _SECTION_CN_RE.match(text)
        or _SECTION_NUMBER_RE.match(text)
        or _SECTION_CN_NUMBER_RE.match(text)
    )


def _classify_heading(metrics: dict, body_size: float) -> int:
    text = metrics["text"].strip()
    chars = metrics["char_count"]
    if not text or chars > 100 or metrics["line_count"] > 4:
        return 0
    if text[-1] in "，。；：、,;":
        return 0
    if is_boilerplate_line(text) and not _is_junk_heading(text):
        return 0

    if _is_junk_heading(text):
        return 1
    if looks_like_chapter_title(text) and chars <= 85 and metrics["line_count"] <= 3:
        return 1
    if _FRONT_BACK_EN_RE.match(text) and chars <= 80:
        return 1
    if looks_like_section_title(text) and chars <= 70 and metrics["line_count"] <= 2:
        return 2

    size_ratio = metrics["max_size"] / max(1.0, body_size)
    large = size_ratio >= 1.24
    very_large = size_ratio >= 1.55
    bold = metrics["bold"]
    centered = metrics["centered"]

    if large and chars <= 70 and metrics["line_count"] <= 3:
        if very_large or centered or bold:
            return 1
        return 2
    if chars <= 16 and metrics["line_count"] == 1 and size_ratio >= 1.10:
        return 2
    if bold and chars <= 50 and metrics["line_count"] <= 2:
        if centered or size_ratio >= 1.1:
            return 2
    if centered and chars <= 42 and (bold or size_ratio >= 1.18):
        return 2
    return 0


def _build_text_blocks(
    document: Document,
    body_size: float,
    *,
    keep_publication_info: bool = False,
) -> list[TextBlock]:
    blocks: list[TextBlock] = []
    for page in document.pages:
        for segment in _page_segments(page, body_size):
            metrics = _segment_metrics(segment, page.width)
            if not keep_publication_info:
                metrics["text"] = strip_publication_tail(metrics["text"])
            if not metrics["text"]:
                continue
            metrics["char_count"] = visible_chars(metrics["text"])
            metrics["is_footnote"] = (
                metrics["size"] < body_size * 0.82
                and min(line.y0 for line in segment) > page.height * 0.45
            )
            level = _classify_heading(metrics, body_size)
            if level:
                kind = "heading"
            elif starts_like_new_paragraph(metrics["text"]):
                kind = "list"
            else:
                kind = "paragraph"
            blocks.append(
                TextBlock(
                    kind=kind,
                    text=metrics["text"],
                    level=level,
                    page_index=page.index,
                    line_count=metrics["line_count"],
                    size=metrics["size"],
                    bold=metrics["bold"],
                    centered=metrics["centered"],
                    is_footnote=metrics["is_footnote"],
                )
            )
    return _dedupe_adjacent_blocks(blocks)


def _dedupe_adjacent_blocks(blocks: list[TextBlock]) -> list[TextBlock]:
    result: list[TextBlock] = []
    for block in blocks:
        if (
            result
            and result[-1].kind == block.kind
            and result[-1].level == block.level
            and result[-1].page_index == block.page_index
            and abs(result[-1].size - block.size) < 0.6
            and normalize_for_match(result[-1].text) == normalize_for_match(block.text)
        ):
            continue
        if not normalize_for_match(block.text) and not block.text.strip():
            continue
        result.append(block)
    return result


def apply_outline_page_classes(document: Document) -> None:
    """Use PDF bookmarks to mark TOC / copyright / index page ranges.

    Scanned tables of contents often have no OCR dot leaders, so bookmark page
    numbers are a much more reliable signal than text patterns.
    """
    if not document.outline:
        return
    entries = sorted(document.outline, key=lambda entry: (entry.page_index, entry.level))
    for entry in entries:
        if not is_junk_heading(entry.title):
            continue
        start = max(0, entry.page_index)
        next_page = document.page_count
        for other in entries:
            if other.page_index > start:
                next_page = min(next_page, other.page_index)
                break
        toc_title = normalize_for_match(entry.title) in {
            "目录", "contents", "tableofcontents",
        }
        for page_index in range(start, min(next_page, document.page_count)):
            page = document.pages[page_index]
            if page.page_class in {"blank", "image"}:
                continue
            page.page_class = "toc" if toc_title else "publication"

    # A scanned chapter-title page can contain only a few characters and look
    # like an image-only page. Never discard a page that starts a real chapter.
    for entry in entries:
        if is_junk_heading(entry.title):
            continue
        page = document.pages[max(0, min(entry.page_index, document.page_count - 1))]
        if page.page_class in {"blank", "image", "toc", "publication"} and page.char_count > 0:
            page.page_class = "content"


def analyze_document(
    document: Document,
    *,
    keep_publication_info: bool = False,
) -> Document:
    """Remove noise, classify pages, and build heading-aware text blocks."""
    # Classify from the original lines: publication pages lose most of their
    # signal lines during noise removal, so classifying afterwards is unreliable.
    for page in document.pages:
        _classify_page(page, keep_publication_info)
    apply_outline_page_classes(document)
    preliminary_size = _estimate_body_size_from_lines(document.pages, content_only=True)
    _remove_noise_lines(document, preliminary_size, keep_publication_info)
    for page in document.pages:
        if page.page_class == "content" and page.char_count == 0:
            page.page_class = "image" if page.image_ratio >= 0.25 else "blank"

    body_size = _estimate_body_size_from_lines(document.pages, content_only=True)
    document.body_size = body_size
    document.text_blocks = _build_text_blocks(
        document,
        body_size,
        keep_publication_info=keep_publication_info,
    )
    return document
