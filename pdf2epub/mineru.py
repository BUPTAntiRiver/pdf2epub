"""Convert MinerU middle-json output into the project's fixed-template EPUB."""

from __future__ import annotations

import json
import re
import uuid
from difflib import SequenceMatcher
from itertools import groupby
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import fitz

from .clean import is_junk_heading
from .model import Book, Chapter, TextBlock
from .textutil import (
    clean_spaces_between_cjk,
    clean_title,
    format_heading,
    is_bad_metadata_value,
    is_boilerplate_line,
    is_page_number,
    normalize_text,
    normalize_title_key,
    strip_publication_tail,
)

_SKIP_TYPES = {
    "header",
    "page_header",
    "footer",
    "page_footer",
    "page_number",
    "image",
    "figure",
    "table",
    "table_body",
    "equation",
    "chart",
}
_TITLE_TYPES = {"paragraph_title", "title", "doc_title"}
_FOOTNOTE_TYPES = {"page_footnote", "footnote"}
_TEXT_TYPES = {"text", "list", "abstract", "reference", "ref_text"}


def load_middle_json(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).expanduser().read_text(encoding="utf-8"))


def _content_text(block: dict[str, Any]) -> str:
    content = block.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                parts.append(str(item.get("content") or item.get("text") or ""))
        return "".join(parts)
    return ""


def _normalize_mineru_text(text: str) -> str:
    """Repair the small textual artefacts common in MinerU's Chinese output."""
    text = normalize_text(text)
    # MinerU occasionally loses the space between Latin words.
    text = re.sub(
        r"(?<=[a-z])(?=[A-Z\u00c0-\u024f][a-z\u00e0-\u00ff])",
        " ",
        text,
    )
    text = re.sub(r"(?<=[A-Za-z])(?=\d{4}\b)", " ", text)
    # Prefer Chinese punctuation when the mark follows a Chinese character.
    for ascii_mark, cjk_mark in (
        (",", "，"),
        (":", "："),
        (";", "；"),
        ("?", "？"),
        ("!", "！"),
    ):
        text = re.sub(
            rf"(?<=[\u3400-\u9fff]){re.escape(ascii_mark)}",
            cjk_mark,
            text,
        )
    return clean_spaces_between_cjk(text)


def _titles_related(left: str, right: str) -> bool:
    a = normalize_title_key(left)
    b = normalize_title_key(right)
    if not a or not b:
        return False
    if a == b:
        return True
    if min(len(a), len(b)) >= 2 and (a in b or b in a):
        return True
    return min(len(a), len(b)) >= 4 and SequenceMatcher(None, a, b).ratio() >= 0.87


def _title_variants_match(left: str, right: str) -> bool:
    a = normalize_title_key(left)
    b = normalize_title_key(right)
    if not a or not b:
        return False
    return a == b or (
        min(len(a), len(b)) >= 4 and SequenceMatcher(None, a, b).ratio() >= 0.87
    )


def _matches_section_title(text: str, section_titles: tuple[str, ...]) -> bool:
    key = normalize_title_key(text)
    if not key:
        return False
    for title in section_titles:
        other = normalize_title_key(title)
        if key == other:
            return True
        if (
            min(len(key), len(other)) >= 4
            and SequenceMatcher(None, key, other).ratio() >= 0.87
        ):
            return True
    return False


def _outline_entries(pdf_path: Path | None) -> list[dict[str, Any]]:
    if pdf_path is None:
        return []
    doc = fitz.open(pdf_path)
    try:
        raw = doc.get_toc(simple=True)
    finally:
        doc.close()
    entries: list[dict[str, Any]] = []
    seen: set[tuple[int, str]] = set()
    for level, title, page in raw:
        title = clean_title(str(title))
        if not title or page < 1:
            continue
        key = (int(page) - 1, normalize_title_key(title))
        if key in seen:
            continue
        seen.add(key)
        entries.append({"level": int(level), "title": title, "page": int(page) - 1})
    entries.sort(key=lambda item: (item["page"], item["level"]))
    return entries


def _outline_chapter_level(outline: list[dict[str, Any]]) -> int:
    levels = {entry["level"] for entry in outline}
    container_levels = [
        level for level in levels if any(other > level for other in levels)
    ]
    return max(container_levels, default=max(levels, default=1))


def _chapter_outline_entries(
    outline: list[dict[str, Any]],
    chapter_level: int,
) -> list[dict[str, Any]]:
    """Choose chapter starts and keep deeper entries as in-chapter headings."""
    chapters: list[dict[str, Any]] = []
    used_pages: set[int] = set()
    for entry in outline:
        if entry["level"] > chapter_level or is_junk_heading(entry["title"]):
            continue
        # Page ranges cannot start twice on the same page without duplicating its text.
        if entry["page"] in used_pages:
            continue
        used_pages.add(entry["page"])
        chapters.append(entry)
    return chapters


def _pdf_metadata(pdf_path: Path | None) -> tuple[str, str]:
    if pdf_path is None:
        return "", ""
    doc = fitz.open(pdf_path)
    try:
        metadata = doc.metadata or {}
    finally:
        doc.close()
    title = clean_title(str(metadata.get("title") or ""))
    author = clean_title(str(metadata.get("author") or ""))
    if title and is_bad_metadata_value(title, kind="title"):
        title = ""
    if author and is_bad_metadata_value(author, kind="author"):
        author = ""
    return title, author


def _blocks_in_range(
    middle: dict[str, Any],
    start_page: int,
    end_page: int,
) -> list[tuple[int, dict[str, Any]]]:
    result: list[tuple[int, dict[str, Any]]] = []
    for page in middle.get("pages", []):
        page_index = int(page.get("page_idx", 0))
        if start_page <= page_index <= end_page:
            for block in page.get("blocks", []):
                result.append((page_index, block))
    return result


def _find_heading_position(
    blocks: list[tuple[int, dict[str, Any]]],
    start_page: int,
    title: str,
) -> int | None:
    for index, (page_index, block) in enumerate(blocks):
        if page_index != start_page:
            continue
        text = _content_text(block)
        block_type = block.get("type") in _TITLE_TYPES
        if (block_type and _titles_related(text, title)) or (
            block.get("type") in _TEXT_TYPES and _title_variants_match(text, title)
        ):
            return index
    return None


def _block_height(block: dict[str, Any]) -> float | None:
    bbox = block.get("bbox")
    if not isinstance(bbox, list) or len(bbox) != 4:
        return None
    return float(bbox[3]) - float(bbox[1])


def _typographic_heading_level(
    block: dict[str, Any],
    title_height: float | None,
) -> int:
    explicit_level = int(block.get("level") or 2)
    height = _block_height(block)
    if height is None:
        return 3 if explicit_level >= 3 else 2
    if explicit_level >= 3:
        return 3
    if title_height and height / title_height >= 0.72:
        return 2
    return 3


def _raster_stroke_density(page: fitz.Page, bbox: list[float]) -> tuple[float, float]:
    """Measure ink coverage and pixels belonging to a solid 3x3 stroke core."""
    rect = page.rect
    clip = fitz.Rect(
        rect.x0 + bbox[0] * rect.width - 1,
        rect.y0 + bbox[1] * rect.height - 1,
        rect.x0 + bbox[2] * rect.width + 1,
        rect.y0 + bbox[3] * rect.height + 1,
    )
    pixmap = page.get_pixmap(
        matrix=fitz.Matrix(4, 4),
        clip=clip,
        colorspace=fitz.csGRAY,
        alpha=False,
    )
    samples = pixmap.samples
    stride = pixmap.stride
    rows: list[bytearray] = []
    ink = 0
    for y in range(pixmap.height):
        row = samples[y * stride:y * stride + pixmap.width]
        binary = bytearray(1 if value < 128 else 0 for value in row)
        ink += sum(binary)
        rows.append(binary)
    if not ink or pixmap.height < 3 or pixmap.width < 3:
        return 0.0, 0.0

    horizontal_cores: list[bytearray] = []
    for row in rows:
        cores = bytearray(max(0, len(row) - 2))
        for x in range(len(cores)):
            cores[x] = 1 if row[x] and row[x + 1] and row[x + 2] else 0
        horizontal_cores.append(cores)
    core = 0
    for y in range(len(horizontal_cores) - 2):
        first, second, third = horizontal_cores[y:y + 3]
        core += sum(
            1
            for x, value in enumerate(first)
            if value and second[x] and third[x]
        )
    return ink / (pixmap.width * pixmap.height), core / ink


def _looks_like_scanned_bold_heading(
    pdf_path: Path | None,
    page_index: int,
    block: dict[str, Any],
    text: str,
) -> bool:
    if pdf_path is None or str(block.get("type", "")) != "text":
        return False
    bbox = block.get("bbox")
    height = _block_height(block)
    if not isinstance(bbox, list) or len(bbox) != 4 or height is None:
        return False
    text = text.strip()
    if (
        not 2 <= len(text) <= 32
        or "\n" in text
        or not 0.014 <= height <= 0.027
        or text.endswith(("。", "，", "；", "、", ".", ","))
    ):
        return False
    if text.startswith("“") and text.endswith("”") and text.count("“") == 1:
        return False

    doc = fitz.open(pdf_path)
    try:
        if page_index >= doc.page_count:
            return False
        ink, core = _raster_stroke_density(doc[page_index], bbox)
    finally:
        doc.close()
    return ink >= 0.27 and core >= 0.49


def _scanned_text_heading_level(
    pdf_path: Path | None,
    page_index: int,
    block: dict[str, Any],
    text: str,
    title_height: float | None,
) -> int | None:
    if pdf_path is None or str(block.get("type", "")) != "text":
        return None
    height = _block_height(block)
    text = text.strip()
    if (
        height is None
        or not 2 <= len(text) <= 32
        or "\n" in text
        or text.endswith(("。", "，", "；", "、", ".", ",", "：", ":"))
        or text.startswith(("(", "（"))
    ):
        return None
    if title_height:
        height_ratio = height / title_height
        if 0.72 <= height_ratio <= 0.88:
            return 2
    if _looks_like_scanned_bold_heading(pdf_path, page_index, block, text):
        return 3
    return None


def _append_paragraph(
    target: list[TextBlock],
    text: str,
    *,
    page_index: int,
    continues_prev: bool = False,
) -> int | None:
    text = strip_publication_tail(_normalize_mineru_text(text))
    if not text or is_boilerplate_line(text):
        return None
    if continues_prev:
        for index in range(len(target) - 1, -1, -1):
            previous = target[index]
            if previous.kind != "paragraph" or previous.is_footnote:
                continue
            target[index] = TextBlock(
                kind="paragraph",
                text=clean_spaces_between_cjk(previous.text + text),
                page_index=page_index,
                line_count=1,
                size=previous.size,
            )
            return index
    target.append(
        TextBlock(
            kind="paragraph",
            text=text,
            page_index=page_index,
            line_count=1,
        )
    )
    return len(target) - 1


def _is_review_heading(text: str, *, in_review: bool = False) -> bool:
    text = text.strip()
    if re.match(r"^豆瓣\s*id", text, re.IGNORECASE):
        return True
    if in_review and re.fullmatch(r"\(.{2,80}\)", text):
        return True
    return bool(
        re.match(
            r"^\(.*(?:大学|学院|博士|讲师|译者|研究生).*\)$",
            text,
        )
    )


def _is_noise_heading(text: str) -> bool:
    text = text.strip()
    return bool(
        re.match(r"^[ivxlcdm]+\s+\S", text, re.IGNORECASE)
        and len(text) <= 24
    )


def _is_diagram_label(text: str) -> bool:
    text = text.strip()
    if len(text) > 30 or " " not in text:
        return False
    if not re.search(r"[\u3400-\u9fff]", text):
        return False
    return bool(re.search(r"(?<![A-Za-z])[A-Z](?![A-Za-z])", text))


def _looks_like_heading(text: str) -> bool:
    text = text.strip()
    if not text or len(text) > 80:
        return False
    if text.endswith(("。", "，", "；", ".", ",")):
        return False
    if re.match(r"^[A-Z][^()]{1,70}\(\d{4}", text):
        return False
    return True


_NOTE_MARK_RE = re.compile(r"(?<![\d])(\d{1,2})(?![\d])")
_NOTE_BAD_BEFORE = re.compile(r"(?:第|年|月|日|页|章|节|卷|部|图|表|注)$")
_NOTE_BAD_AFTER = re.compile(
    r"^(?:年|月|日|页|章|节|%|世纪|年代|个|种|次|位|名|岁|点|线|号)"
)


def _circled_numbers() -> dict[str, int]:
    ranges = (
        (0x2460, 20, 1),
        (0x2474, 20, 1),
        (0x24EB, 10, 11),
        (0x24F5, 10, 1),
        (0x2776, 10, 1),
        (0x2780, 10, 1),
        (0x278A, 10, 1),
        (0x3251, 15, 21),
        (0x32B1, 15, 36),
    )
    return {
        chr(codepoint): first + offset
        for start, count, first in ranges
        for offset, codepoint in enumerate(range(start, start + count))
    }


_CIRCLED_NUMBERS = _circled_numbers()
_NOTE_BOUNDARY = re.compile(r"(?:[。！？；.!?;]|译者注)$")


def _parse_note_marker(text: str) -> tuple[str | None, int | None, int]:
    """Return the marker style, local number, and consumed prefix length."""
    stripped = text.lstrip()
    prefix_length = len(text) - len(stripped)
    if stripped and stripped[0] in _CIRCLED_NUMBERS:
        return "circled", _CIRCLED_NUMBERS[stripped[0]], prefix_length + 1
    match = re.match(r"^\s*(\d{1,3})[\s.、]\s*", text)
    if match:
        return "arabic", int(match.group(1)), match.end()
    return None, None, 0


def _split_note_block(text: str) -> list[str]:
    """Split a MinerU footnote block that contains several circled notes."""
    text = text.strip()
    marker_kind, number, _ = _parse_note_marker(text)
    if marker_kind != "circled" or number is None:
        return [text] if text else []

    parts: list[str] = []
    start = 0
    expected = number + 1
    for position, character in enumerate(text[1:], start=1):
        if _CIRCLED_NUMBERS.get(character) != expected:
            continue
        if not _NOTE_BOUNDARY.search(text[:position].rstrip()):
            continue
        parts.append(text[start:position].strip())
        start = position
        expected += 1
    parts.append(text[start:].strip())
    return parts


def _mask_note_sentinels(text: str) -> str:
    return re.sub(r"\ue000[^\ue001]*\ue001\d+\ue002", lambda m: " " * len(m.group(0)), text)


def _marker_positions(text: str, number: int, marker_kind: str) -> list[int]:
    masked = _mask_note_sentinels(text)
    if marker_kind == "circled":
        return [
            position
            for position, character in enumerate(masked)
            if position > 0 and _CIRCLED_NUMBERS.get(character) == number
        ]
    positions: list[int] = []
    for match in _NOTE_MARK_RE.finditer(masked):
        if int(match.group(1)) != number:
            continue
        before = masked[max(0, match.start() - 2):match.start()]
        after = masked[match.end():match.end() + 2]
        if _NOTE_BAD_BEFORE.search(before) or _NOTE_BAD_AFTER.search(after):
            continue
        previous = masked[match.start() - 1] if match.start() > 0 else ""
        following = masked[match.end()] if match.end() < len(masked) else ""
        if re.match(r"[\u3400-\u9fff\)\）\”\’\》\】]", previous) or re.match(
            r"[\u3400-\u9fff（\(\“\‘\《\【、，,。；;：:]", following
        ):
            positions.append(match.start())
    return positions


def _candidate_map(
    body: list[TextBlock],
    indices: list[int],
    specs: list[dict[str, Any]],
) -> dict[int, list[tuple[int, int]]]:
    result: dict[int, list[tuple[int, int]]] = {}
    for spec_index, spec in enumerate(specs):
        number = int(spec["local_number"])
        marker_kind = spec.get("marker_kind")
        positions: list[tuple[int, int]] = []
        if marker_kind is None:
            result[spec_index] = positions
            continue
        for index in indices:
            block = body[index]
            if block.kind != "paragraph" or block.is_footnote:
                continue
            for position in _marker_positions(block.text, number, marker_kind):
                positions.append((index, position))
                break
        result[spec_index] = positions
    return result


def _link_page_markers(
    body: list[TextBlock],
    current_indices: list[int],
    previous_indices: list[int],
    specs: list[dict[str, Any]],
) -> None:
    current = _candidate_map(body, current_indices, specs)
    previous = _candidate_map(body, previous_indices, specs)

    if all(current[index] for index in range(len(specs))):
        source = current
    elif all(previous[index] for index in range(len(specs))):
        source = previous
    else:
        source = {
            index: (current[index] if current[index] else previous[index])
            for index in range(len(specs))
        }

    used: set[tuple[int, int]] = set()
    replacements: list[tuple[int, int, int, str, int]] = []
    for spec_index, spec in enumerate(specs):
        chosen: tuple[int, int] | None = None
        for candidate in source.get(spec_index, []):
            if candidate not in used:
                chosen = candidate
                break
        if chosen is None:
            spec["backlink"] = ""
            continue
        index, position = chosen
        used.add(chosen)
        replacements.append(
            (
                index,
                position,
                position + int(spec["marker_length"]),
                spec["note_id"],
                spec["sequence"],
            )
        )
        spec["backlink"] = f"#fnref-{spec['note_id']}"

    for index, start, end, note_id, sequence in sorted(replacements, reverse=True):
        block = body[index]
        block.text = (
            block.text[:start]
            + f"\ue000{note_id}\ue001{sequence}\ue002"
            + block.text[end:]
        )


def _build_body(
    blocks: list[tuple[int, dict[str, Any]]],
    *,
    start_page: int,
    title: str,
    pdf_path: Path | None = None,
    section_titles: tuple[str, ...] = (),
) -> list[TextBlock]:
    heading_position = _find_heading_position(blocks, start_page, title)
    title_height = None
    if heading_position is not None:
        title_height = _block_height(blocks[heading_position][1])
        blocks = blocks[heading_position + 1:]

    body: list[TextBlock] = []
    all_specs: list[dict[str, Any]] = []
    skip_review = False
    total_notes = 0
    previous_indices: list[int] = []

    for page_index, page_blocks_iter in groupby(blocks, key=lambda item: item[0]):
        page_start = len(body)
        touched_indices: set[int] = set()
        page_notes: list[str] = []
        seen_notes: set[str] = set()

        for _page, block in page_blocks_iter:
            block_type = str(block.get("type", ""))
            text = _content_text(block)
            if not text:
                continue
            if block_type in _FOOTNOTE_TYPES:
                note = strip_publication_tail(_normalize_mineru_text(text))
                for part in _split_note_block(note):
                    key = normalize_title_key(part)
                    if key and key not in seen_notes:
                        seen_notes.add(key)
                        page_notes.append(part)
                continue
            if block_type in _SKIP_TYPES:
                continue
            if block_type in _TITLE_TYPES:
                if is_junk_heading(text):
                    break
                if _is_review_heading(text, in_review=skip_review):
                    skip_review = True
                    continue
                if _is_noise_heading(text) or _is_diagram_label(text):
                    continue
                skip_review = False
                if not _looks_like_heading(text):
                    appended = _append_paragraph(body, text, page_index=page_index)
                    if appended is not None:
                        touched_indices.add(appended)
                    continue
                level = (
                    2
                    if _matches_section_title(text, section_titles)
                    else _typographic_heading_level(block, title_height)
                )
                body.append(
                    TextBlock(
                        kind="heading",
                        text=format_heading(text),
                        level=level,
                        page_index=page_index,
                        line_count=1,
                    )
                )
                continue
            if block_type in _TEXT_TYPES or block_type == "":
                if _is_review_heading(text, in_review=skip_review):
                    skip_review = True
                    continue
                if skip_review:
                    continue
                if is_page_number(text) and len(text) <= 8:
                    continue
                heading_level = None
                if _looks_like_heading(text) and _matches_section_title(
                    text, section_titles
                ):
                    heading_level = 2
                else:
                    heading_level = _scanned_text_heading_level(
                        pdf_path,
                        page_index,
                        block,
                        text,
                        title_height,
                    )
                if heading_level is not None:
                    body.append(
                        TextBlock(
                            kind="heading",
                            text=format_heading(text),
                            level=heading_level,
                            page_index=page_index,
                            line_count=1,
                        )
                    )
                    continue
                appended = _append_paragraph(
                    body,
                    text,
                    page_index=page_index,
                    continues_prev=bool(block.get("continues_prev")),
                )
                if appended is not None:
                    touched_indices.add(appended)

        current_indices = sorted(touched_indices)
        if page_notes:
            note_page = page_index + 1
            specs: list[dict[str, Any]] = []
            for index, note in enumerate(page_notes, start=1):
                marker_kind, marker_number, marker_length = _parse_note_marker(note)
                local_number = marker_number if marker_number is not None else index
                note_body = note[marker_length:].strip() if marker_length else note
                specs.append(
                    {
                        "text": note_body or note,
                        "local_number": local_number,
                        "marker_kind": marker_kind,
                        "marker_length": marker_length,
                        "sequence": total_notes + index,
                        "note_page": note_page,
                        "note_id": f"fn-p{note_page}-{index}",
                        "backlink": "",
                    }
                )
            _link_page_markers(body, current_indices, previous_indices, specs)
            all_specs.extend(specs)
            total_notes += len(page_notes)

        previous_indices = current_indices

    if all_specs:
        body.append(
            TextBlock(
                kind="heading",
                text="注释",
                level=2,
                page_index=all_specs[-1]["note_page"] - 1,
                line_count=1,
            )
        )
        for spec in all_specs:
            body.append(
                TextBlock(
                    kind="paragraph",
                    text=spec["text"],
                    page_index=spec["note_page"] - 1,
                    is_footnote=True,
                    note_page=spec["note_page"],
                    note_number=spec["sequence"],
                    note_id=spec["note_id"],
                    backlink=spec["backlink"],
                )
            )
    return body


def _format_chapter_title(title: str) -> str:
    title = format_heading(title)
    # Some scanned tables of contents append the article author to the title.
    return re.sub(
        r"^(.+?[？?])([\u4e00-\u9fff]{2,8})$",
        r"\1——\2",
        title,
    )


def _chapter_from_outline(
    middle: dict[str, Any],
    entry: dict[str, Any],
    end_page: int,
    *,
    pdf_path: Path | None = None,
    section_titles: tuple[str, ...] = (),
) -> Chapter:
    start_page = int(entry["page"])
    blocks = _blocks_in_range(middle, start_page, end_page)
    chapter_title = entry["title"]
    heading_position = _find_heading_position(blocks, start_page, chapter_title)
    if heading_position is not None:
        scanned_title = _normalize_mineru_text(
            _content_text(blocks[heading_position][1])
        )
        if (
            len(scanned_title) <= 80
            and _title_variants_match(scanned_title, chapter_title)
        ):
            chapter_title = scanned_title
    body = _build_body(
        blocks,
        start_page=start_page,
        title=entry["title"],
        pdf_path=pdf_path,
        section_titles=section_titles,
    )
    return Chapter(
        title=_format_chapter_title(chapter_title),
        blocks=body,
        start_page=start_page,
        end_page=max((block.page_index for block in body), default=start_page),
        source="mineru-outline",
    )


def _fallback_chapter(
    middle: dict[str, Any],
    *,
    pdf_path: Path | None = None,
) -> Chapter:
    """No PDF outline: keep the whole document as one readable chapter."""
    blocks = _blocks_in_range(middle, 0, 10**9)
    body = _build_body(blocks, start_page=0, title="", pdf_path=pdf_path)
    if not body:
        raise ValueError("MinerU 输出中没有可用的正文文字。")
    return Chapter(
        title="正文",
        blocks=body,
        start_page=0,
        end_page=max(block.page_index for block in body),
        source="mineru-fallback",
    )


def build_book(
    middle: dict[str, Any],
    *,
    pdf_path: str | Path | None = None,
    title: str | None = None,
    author: str | None = None,
    language: str = "zh-CN",
) -> Book:
    pdf = Path(pdf_path).expanduser() if pdf_path else None
    outline = _outline_entries(pdf)
    chapter_level = _outline_chapter_level(outline)
    chapter_entries = _chapter_outline_entries(outline, chapter_level)
    boundaries = [entry for entry in outline if entry["level"] <= chapter_level]
    section_titles = tuple(
        entry["title"]
        for entry in outline
        if entry["level"] > chapter_level and not is_junk_heading(entry["title"])
    )
    chapters: list[Chapter] = []
    if chapter_entries:
        for entry in chapter_entries:
            next_page = next(
                (
                    other["page"]
                    for other in boundaries
                    if other["page"] > entry["page"]
                ),
                None,
            )
            end_page = next_page - 1 if next_page is not None else 10**9
            chapters.append(
                _chapter_from_outline(
                    middle,
                    entry,
                    end_page,
                    pdf_path=pdf,
                    section_titles=section_titles,
                )
            )
    else:
        chapters = [_fallback_chapter(middle, pdf_path=pdf)]

    chapters = [chapter for chapter in chapters if chapter.title]
    if not chapters:
        raise ValueError("MinerU 输出中没有可用的章节。")

    metadata_title, metadata_author = _pdf_metadata(pdf)
    book_title = clean_title(title or metadata_title or chapters[0].title)
    book_author = (author if author is not None else metadata_author).strip()
    stable_id = str(
        uuid.uuid5(
            uuid.NAMESPACE_URL,
            f"mineru:{pdf or ''}:{book_title}:{book_author}:{len(chapters)}",
        )
    )
    return Book(
        title=book_title,
        author=book_author,
        language=language,
        chapters=chapters,
        source_path=pdf or Path("mineru.pdf"),
        identifier=f"urn:uuid:{stable_id}",
        generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def build_report(book: Book) -> dict[str, Any]:
    return {
        "book": {
            "title": book.title,
            "author": book.author,
            "language": book.language,
            "identifier": book.identifier,
            "chapters": len(book.chapters),
            "characters": book.char_count,
        },
        "chapters": [
            {
                "index": index,
                "title": chapter.title,
                "start_page": chapter.start_page + 1,
                "end_page": chapter.end_page + 1,
                "characters": chapter.char_count,
                "paragraphs": sum(
                    1 for block in chapter.blocks if block.kind == "paragraph"
                ),
                "footnotes": sum(1 for block in chapter.blocks if block.is_footnote),
                "note_refs": sum(
                    block.text.count("\ue000") for block in chapter.blocks
                ),
                "source": chapter.source,
            }
            for index, chapter in enumerate(book.chapters, start=1)
        ],
    }
