"""Turn cleaned text blocks into a book with chapters and metadata."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .extract import Pdf2EpubError
from .model import Book, Chapter, Document, OutlineEntry, TextBlock
from .textutil import (
    clean_author,
    clean_title,
    ends_sentence,
    format_heading,
    guess_language,
    is_bad_metadata_value,
    normalize_title_key,
    smart_join,
    starts_like_new_paragraph,
    title_from_filename,
)
from .clean import (
    is_junk_heading,
    looks_like_chapter_title,
    looks_like_section_title,
)


class StructureError(Pdf2EpubError):
    pass


_FRONT_BACK_KEYS = (
    "前言", "序言", "序", "自序", "译序", "推荐序", "导读", "导言", "导论",
    "绪论", "引言", "楔子", "序幕", "后记", "尾声", "跋", "附录", "致谢",
    "参考文献", "注释", "尾注", "译后记", "编后记", "写在前面", "编者的话",
    "译者的话", "致读者",
)
_FRONT_BACK_EN_RE = re.compile(
    r"^(?:prologue|preface|foreword|introduction|epilogue|afterword|"
    r"acknowledg(?:e)?ments?|appendix|bibliography|notes?|"
    r"author'?s\s+note|translator'?s\s+note)\b",
    re.IGNORECASE,
)
_PART_TITLE_RE = re.compile(
    r"^(?:part|book)\s+(?:\d+|[ivxlcdm]+|one|two|three|four|five|six|seven|eight|nine|ten)\b"
    r"|^[上中下][篇部卷]$|^第[一二三四五六七八九十0-9]+[部卷篇]$",
    re.IGNORECASE,
)


def _is_front_back_title(text: str) -> bool:
    text = clean_title(text)
    if not text:
        return False
    if _FRONT_BACK_EN_RE.match(text):
        return True
    for key in _FRONT_BACK_KEYS:
        if text == key:
            return True
        if text.startswith(key) and len(text) <= len(key) + 30:
            rest = text[len(key):].lstrip("：:·—- ")
            if not rest or not re.search(r"[。！？!?]", rest):
                return True
    return False


def _is_part_title(text: str) -> bool:
    return bool(_PART_TITLE_RE.match(clean_title(text)))


def _block_allowed(block: TextBlock, document: Document, keep_publication_info: bool) -> bool:
    page = document.pages[block.page_index]
    if page.page_class in {"blank", "image"}:
        return False
    if page.page_class in {"toc", "publication"} and not keep_publication_info:
        return False
    if not block.text.strip():
        return False
    return True


def _allowed_blocks(document: Document, keep_publication_info: bool) -> list[TextBlock]:
    return [
        block
        for block in document.text_blocks
        if _block_allowed(block, document, keep_publication_info)
    ]


def _choose_heading_level(blocks: list[TextBlock]) -> int:
    h1 = [block for block in blocks if block.kind == "heading" and block.level == 1]
    h2 = [block for block in blocks if block.kind == "heading" and block.level == 2]
    if len(h1) >= 2:
        return 1
    if len(h1) == 1:
        title = h1[0].text
        if looks_like_chapter_title(title) or _is_front_back_title(title) or is_junk_heading(title):
            return 1
        if len(h2) >= 2:
            return 2
        return 1
    if h2:
        return 2
    return 0


def _titles_related(left: str, right: str) -> bool:
    a = normalize_title_key(left)
    b = normalize_title_key(right)
    if not a or not b:
        return False
    if a == b:
        return True
    if min(len(a), len(b)) < 2:
        return False
    if a in b or b in a:
        shorter = a if len(a) < len(b) else b
        return (
            len(shorter) >= 4
            or looks_like_chapter_title(shorter)
            or _is_front_back_title(shorter)
            or is_junk_heading(shorter)
        )
    return False


def _titles_match(left: str, right: str) -> bool:
    a = normalize_title_key(left)
    b = normalize_title_key(right)
    if not a or not b:
        return False
    if a == b:
        return True
    if min(len(a), len(b)) >= 4 and (a in b or b in a):
        return True
    return False


def _merge_page_spanning_paragraphs(
    blocks: list[TextBlock],
    body_size: float,
) -> list[TextBlock]:
    """Re-join fragments that belong to one logical paragraph."""
    merged: list[TextBlock] = []

    def body_like(block: TextBlock) -> bool:
        return body_size * 0.80 <= block.size <= body_size * 1.40

    def parenthetical_continuation(block: TextBlock) -> bool:
        return block.kind == "list" and bool(
            re.match(r"^\s*[（(]", block.text)
        )

    for block in blocks:
        previous = merged[-1] if merged else None
        if (
            previous is not None
            and previous.kind == "paragraph"
            and (block.kind == "paragraph" or parenthetical_continuation(block))
            and body_like(previous)
            and body_like(block)
            and not ends_sentence(previous.text)
            and not previous.text.rstrip().endswith(("：", ":"))
            and (
                parenthetical_continuation(block)
                or not starts_like_new_paragraph(block.text)
            )
        ):
            merged[-1] = TextBlock(
                kind="paragraph",
                text=smart_join(previous.text, block.text),
                level=0,
                page_index=block.page_index,
                line_count=previous.line_count + block.line_count,
                size=(previous.size + block.size) / 2.0,
                bold=previous.bold and block.bold,
                centered=False,
            )
            continue
        merged.append(block)
    return merged


def _heading_contained(heading: str, title: str) -> bool:
    a = normalize_title_key(heading)
    b = normalize_title_key(title)
    return bool(a and b and len(a) >= 2 and a != b and a in b)


def _clean_body_blocks(
    blocks: list[TextBlock],
    *,
    chapter_title: str,
    body_size: float,
) -> list[TextBlock]:
    """Remove a duplicated title and stop at an index / author-bio section."""
    cleaned = list(blocks)
    while (
        cleaned
        and cleaned[0].kind == "heading"
        and (
            _titles_match(cleaned[0].text, chapter_title)
            or _heading_contained(cleaned[0].text, chapter_title)
        )
    ):
        cleaned.pop(0)
    for index, block in enumerate(cleaned):
        if block.kind == "heading" and is_junk_heading(block.text):
            cleaned = cleaned[:index]
            break
    cleaned = [block for block in cleaned if block.text.strip()]
    notes = [block for block in cleaned if block.is_footnote]
    main = [block for block in cleaned if not block.is_footnote]
    main = _merge_page_spanning_paragraphs(main, body_size)
    if notes:
        has_notes_heading = any(
            block.kind == "heading" and normalize_title_key(block.text) == "注释"
            for block in main
        )
        if not has_notes_heading:
            main.append(
                TextBlock(
                    kind="heading",
                    level=2,
                    text="注释",
                    page_index=notes[0].page_index,
                    line_count=1,
                    size=body_size,
                    bold=False,
                    centered=False,
                )
            )
        main.extend(notes)
    return main


def _merge_subtitle(
    title: str,
    blocks: list[TextBlock],
    *,
    start_page: int,
    chapter_level: int,
) -> tuple[str, list[TextBlock]]:
    """Merge a immediately-following short display line into the chapter title."""
    if not blocks:
        return title, blocks
    first = blocks[0]
    if (
        first.kind == "heading"
        and first.page_index == start_page
        and len(title) <= 30
        and len(title) + len(first.text) <= 80
        and not looks_like_section_title(first.text)
        and not looks_like_chapter_title(first.text)
        and not _is_front_back_title(first.text)
        and not is_junk_heading(first.text)
        and first.level >= chapter_level
        and normalize_title_key(first.text) not in normalize_title_key(title)
    ):
        return f"{title} {first.text}".strip(), blocks[1:]
    return title, blocks


def _merge_adjacent_title_headings(
    blocks: list[TextBlock],
    level: int,
) -> list[TextBlock]:
    """Join display titles that a PDF emits as two adjacent heading blocks."""
    merged: list[TextBlock] = []
    for block in blocks:
        if (
            merged
            and merged[-1].kind == "heading"
            and block.kind == "heading"
            and merged[-1].level == level
            and block.level == level
            and merged[-1].page_index == block.page_index
            and len(merged[-1].text) + len(block.text) <= 90
            and not looks_like_chapter_title(block.text)
            and not looks_like_section_title(block.text)
            and not _is_front_back_title(block.text)
            and not is_junk_heading(block.text)
            and not _is_part_title(block.text)
        ):
            merged[-1] = TextBlock(
                kind="heading",
                text=format_heading(f"{previous.text} {block.text}"),
                level=level,
                page_index=previous.page_index,
                line_count=previous.line_count + block.line_count,
                size=max(previous.size, block.size),
                bold=previous.bold or block.bold,
                centered=previous.centered or block.centered,
            )
            continue
        merged.append(block)
    return merged


def _heading_chapters(
    blocks: list[TextBlock],
    level: int,
    body_size: float,
) -> list[Chapter]:
    blocks = _merge_adjacent_title_headings(blocks, level)
    heading_indices = [
        index
        for index, block in enumerate(blocks)
        if block.kind == "heading" and block.level == level
    ]
    if not heading_indices:
        return []

    chapters: list[Chapter] = []
    for position, start_index in enumerate(heading_indices):
        end_index = heading_indices[position + 1] if position + 1 < len(heading_indices) else len(blocks)
        heading = blocks[start_index]
        if is_junk_heading(heading.text):
            continue
        title = format_heading(heading.text)
        body = blocks[start_index + 1:end_index]
        body = _clean_body_blocks(body, chapter_title=title, body_size=body_size)
        if (
            not chapters
            and not looks_like_chapter_title(title)
            and not _is_front_back_title(title)
            and sum(block.char_count for block in body) < 80
        ):
            # A title page / author line, not the opening of the body.
            continue
        title, body = _merge_subtitle(
            title,
            body,
            start_page=heading.page_index,
            chapter_level=level,
        )
        body = _clean_body_blocks(body, chapter_title=title, body_size=body_size)
        if not body:
            continue
        end_page = max(block.page_index for block in body)
        chapters.append(
            Chapter(
                title=title or f"第{len(chapters) + 1}章",
                blocks=body,
                start_page=heading.page_index,
                end_page=end_page,
                source="heading",
            )
        )
    return chapters


def _outline_level(entries: list[OutlineEntry]) -> int:
    by_level: dict[int, list[OutlineEntry]] = {}
    for entry in entries:
        by_level.setdefault(entry.level, []).append(entry)
    for level in sorted(by_level):
        content = [entry for entry in by_level[level] if not is_junk_heading(entry.title)]
        if len(content) >= 2:
            if all(_is_part_title(entry.title) for entry in content):
                deeper = by_level.get(level + 1, [])
                if len([entry for entry in deeper if not is_junk_heading(entry.title)]) >= 2:
                    continue
            return level
    levels = [level for level, items in by_level.items() if any(not is_junk_heading(e.title) for e in items)]
    return min(levels) if levels else 0


def _outline_anchor(
    blocks: list[TextBlock],
    entry: OutlineEntry,
) -> tuple[int, int] | None:
    """Return (index of the printed heading, index where body starts)."""
    positions = [
        index
        for index, block in enumerate(blocks)
        if block.page_index == entry.page_index
    ]
    if not positions:
        return None
    for index in positions:
        if _titles_related(blocks[index].text, entry.title):
            return index, index + 1
    for index in positions:
        if blocks[index].kind == "heading" and blocks[index].level == 1:
            return index, index + 1
    return positions[0], positions[0]


def _outline_chapters(
    document: Document,
    blocks: list[TextBlock],
) -> list[Chapter]:
    entries = [entry for entry in document.outline if not is_junk_heading(entry.title)]
    if len(entries) < 2:
        return []
    level = _outline_level(entries)
    if level == 0:
        return []
    chosen = [entry for entry in entries if entry.level == level]
    chosen.sort(key=lambda entry: (entry.page_index, entry.title))
    deduped: list[OutlineEntry] = []
    for entry in chosen:
        if deduped and deduped[-1].page_index == entry.page_index:
            if _titles_match(deduped[-1].title, entry.title):
                continue
        deduped.append(entry)
    if len(deduped) < 2:
        return []

    anchors: list[tuple[OutlineEntry, int, int]] = []
    for entry in deduped:
        anchor = _outline_anchor(blocks, entry)
        if anchor is None:
            continue
        start, body_start = anchor
        if anchors and anchors[-1][1] == start:
            # Same printed heading already covers this bookmark.
            continue
        anchors.append((entry, start, body_start))
    if len(anchors) < 2:
        return []

    chapters: list[Chapter] = []
    for index, (entry, _start, body_start) in enumerate(anchors):
        end = anchors[index + 1][1] if index + 1 < len(anchors) else len(blocks)
        body = blocks[body_start:end]
        title = format_heading(entry.title)
        body = _clean_body_blocks(body, chapter_title=title, body_size=document.body_size)
        title, body = _merge_subtitle(
            title,
            body,
            start_page=entry.page_index,
            chapter_level=level,
        )
        body = _clean_body_blocks(body, chapter_title=title, body_size=document.body_size)
        # A part-divider page may contain only its title. Keep the chapter so
        # the EPUB navigation still reflects the book's structure.
        chapters.append(
            Chapter(
                title=title,
                blocks=body,
                start_page=entry.page_index,
                end_page=(
                    max(block.page_index for block in body)
                    if body
                    else entry.page_index
                ),
                source="outline",
            )
        )
    return chapters


def _overlay_outline_titles(
    chapters: list[Chapter],
    outline: list[OutlineEntry],
) -> None:
    if not chapters or not outline:
        return
    for chapter in chapters:
        exact_page = [
            entry
            for entry in outline
            if entry.page_index == chapter.start_page
            and not is_junk_heading(entry.title)
        ]
        if exact_page:
            matching = [
                entry for entry in exact_page if _titles_related(entry.title, chapter.title)
            ]
            candidate = max(matching, key=lambda entry: len(entry.title)) if matching else None
        else:
            nearby = [
                entry
                for entry in outline
                if abs(entry.page_index - chapter.start_page) == 1
                and not is_junk_heading(entry.title)
                and _titles_related(entry.title, chapter.title)
            ]
            candidate = max(nearby, key=lambda entry: len(entry.title)) if nearby else None
        if candidate and len(candidate.title) >= len(chapter.title):
            chapter.title = format_heading(candidate.title)


def _front_back_heading_chapters(
    document: Document,
    blocks: list[TextBlock],
    outline_chapters: list[Chapter],
) -> list[Chapter]:
    """Recover a preface/epilogue that is printed but absent from the PDF outline."""
    if not outline_chapters:
        return []
    first_page = min(chapter.start_page for chapter in outline_chapters)
    last_page = max(chapter.end_page for chapter in outline_chapters)
    candidates = [
        block
        for block in blocks
        if block.kind == "heading"
        and block.level == 1
        and _is_front_back_title(block.text)
        and (block.page_index < first_page or block.page_index > last_page)
    ]
    if not candidates:
        return []

    all_starts = sorted(chapter.start_page for chapter in outline_chapters)
    result: list[Chapter] = []
    for block in candidates:
        next_starts = [page for page in all_starts if page > block.page_index]
        end_page = next_starts[0] - 1 if next_starts else document.page_count - 1
        body = [
            item
            for item in blocks
            if block.page_index < item.page_index <= end_page
        ]
        body = _clean_body_blocks(body, chapter_title=block.text, body_size=document.body_size)
        if not body:
            continue
        result.append(
            Chapter(
                title=format_heading(block.text),
                blocks=body,
                start_page=block.page_index,
                end_page=max(item.page_index for item in body),
                source="heading",
            )
        )
    return result


def _fallback_chapter(
    document: Document,
    blocks: list[TextBlock],
    language: str,
) -> list[Chapter]:
    if not blocks:
        raise StructureError(
            "没有提取到可用的正文文字。若这是扫描版 PDF，请尝试 --ocr always。"
        )
    start_index = 0
    for index, block in enumerate(blocks):
        page = document.pages[block.page_index]
        if page.page_class == "content" and page.char_count >= 80:
            start_index = index
            break
    selected = blocks[start_index:]
    if not selected:
        selected = blocks
    title = "正文" if language.lower().startswith("zh") else "Text"
    return [
        Chapter(
            title=title,
            blocks=selected,
            start_page=selected[0].page_index,
            end_page=selected[-1].page_index,
            source="fallback",
        )
    ]


def _dedupe_chapters(chapters: list[Chapter]) -> list[Chapter]:
    result: list[Chapter] = []
    seen: set[tuple[str, int]] = set()
    for chapter in sorted(chapters, key=lambda item: item.start_page):
        key = (normalize_title_key(chapter.title), chapter.start_page)
        if key in seen:
            continue
        seen.add(key)
        result.append(chapter)
    return result


def _infer_title_from_pages(document: Document) -> str:
    """Find a plausible display title on the title page when metadata is absent."""
    candidates: list[tuple[float, int, str]] = []
    for block in document.text_blocks:
        if block.page_index > 5:
            break
        if block.kind != "heading":
            continue
        text = format_heading(block.text)
        if len(text) < 2 or len(text) > 90:
            continue
        if (
            looks_like_chapter_title(text)
            or _is_front_back_title(text)
            or is_junk_heading(text)
            or "出版社" in text
            or "出版公司" in text
            or text.lower().startswith("arxiv:")
            or text.lower() in {"contents", "table of contents"}
        ):
            continue
        if block.size < max(12.0, document.body_size * 1.35):
            continue
        candidates.append((block.size, -block.page_index, text))
    if not candidates:
        return ""
    return sorted(candidates, reverse=True)[0][2]


def _pick_title(document: Document, override: str | None) -> str:
    if override and override.strip():
        return clean_title(override)
    metadata_title = document.metadata.get("title", "")
    if metadata_title and not is_bad_metadata_value(metadata_title, kind="title"):
        return clean_title(metadata_title)
    inferred = _infer_title_from_pages(document)
    if inferred and not is_bad_metadata_value(inferred, kind="title"):
        return inferred
    return title_from_filename(document.source_path)


def _pick_author(document: Document, override: str | None) -> str:
    if override is not None:
        return clean_author(override)
    metadata_author = document.metadata.get("author", "")
    if metadata_author and not is_bad_metadata_value(metadata_author, kind="author"):
        return clean_author(metadata_author)
    return ""


def build_book(
    document: Document,
    *,
    title: str | None = None,
    author: str | None = None,
    language: str | None = None,
    identifier: str | None = None,
    css_extra: str = "",
    keep_publication_info: bool = False,
) -> Book:
    blocks = _allowed_blocks(document, keep_publication_info)
    if not blocks:
        raise StructureError(
            "没有提取到可用的正文文字。若这是扫描版 PDF，请尝试 --ocr always。"
        )

    book_title = _pick_title(document, title)
    book_author = _pick_author(document, author)
    sample_text = "\n".join(block.text for block in blocks[:120])[:20000]
    book_language = language or guess_language(sample_text)
    if language:
        parts = language.replace("_", "-").split("-")
        parts[0] = parts[0].lower()
        book_language = "-".join(parts)

    heading_level = _choose_heading_level(blocks)
    heading_chapters = (
        _heading_chapters(blocks, heading_level, document.body_size) if heading_level else []
    )
    outline_chapters = _outline_chapters(document, blocks)

    if outline_chapters and (
        not heading_chapters
        or len(outline_chapters) >= max(2, len(heading_chapters) // 2)
    ):
        chapters = outline_chapters
        chapters.extend(
            _front_back_heading_chapters(document, blocks, outline_chapters)
        )
    elif heading_chapters:
        chapters = heading_chapters
        _overlay_outline_titles(chapters, document.outline)
    elif outline_chapters:
        chapters = outline_chapters
    else:
        chapters = _fallback_chapter(document, blocks, book_language)

    chapters = _dedupe_chapters(chapters)
    if not chapters:
        raise StructureError(
            "无法确定正文章节。PDF 可能是扫描件、纯图片或排版过于特殊。"
        )
    if keep_publication_info:
        first_start = min(chapter.start_page for chapter in chapters)
        front_blocks = [block for block in blocks if block.page_index < first_start]
        if front_blocks:
            front_title = "前置内容" if book_language.lower().startswith("zh") else "Front Matter"
            chapters.insert(
                0,
                Chapter(
                    title=front_title,
                    blocks=front_blocks,
                    start_page=front_blocks[0].page_index,
                    end_page=front_blocks[-1].page_index,
                    source="frontmatter",
                ),
            )

    stable_id = identifier or str(
        uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"pdf2epub:{document.source_path.name}:{book_title}:{book_author}:"
            f"{document.page_count}:{len(blocks)}",
        )
    )
    if not stable_id.startswith("urn:"):
        stable_id = f"urn:uuid:{stable_id}" if _looks_like_uuid(stable_id) else stable_id

    return Book(
        title=book_title,
        author=book_author,
        language=book_language,
        chapters=chapters,
        source_path=document.source_path,
        identifier=stable_id,
        css_extra=css_extra,
        generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def _looks_like_uuid(value: str) -> bool:
    return bool(
        re.fullmatch(
            r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
            r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
            value,
        )
    )
