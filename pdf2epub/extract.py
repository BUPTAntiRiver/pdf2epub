"""PDF text extraction with optional OCR and simple multi-column ordering."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, Iterable

import fitz  # PyMuPDF

from .model import Document, GlyphLine, OutlineEntry, Page, RawBlock
from .textutil import clean_title, normalize_for_match, normalize_ocr_text, normalize_text, smart_join


class Pdf2EpubError(Exception):
    """Base class for expected conversion errors."""


class PdfReadError(Pdf2EpubError):
    pass


class PdfPasswordError(Pdf2EpubError):
    pass


class OcrUnavailableError(Pdf2EpubError):
    pass


def _area(bbox: Iterable[float]) -> float:
    x0, y0, x1, y1 = bbox
    return max(0.0, x1 - x0) * max(0.0, y1 - y0)


def _span_join(spans: list[dict]) -> str:
    text = ""
    for span in spans:
        fragment = span.get("text", "")
        if not fragment:
            continue
        text = smart_join(text, fragment) if text else fragment
    return normalize_text(text)


def _line_from_spans(
    spans: list[dict],
    page: fitz.Page,
    page_index: int,
    block_index: int,
    line_index: int,
) -> GlyphLine | None:
    usable = [span for span in spans if str(span.get("text", "")).strip()]
    if not usable:
        return None
    text = _span_join(usable)
    if not text:
        return None

    total_chars = sum(max(1, len(str(span.get("text", "")).strip())) for span in usable)
    size = sum(float(span.get("size", 0.0)) * max(1, len(str(span.get("text", "")).strip()))
               for span in usable) / total_chars
    bold_chars = sum(
        max(1, len(str(span.get("text", "")).strip()))
        for span in usable
        if int(span.get("flags", 0)) & 16
    )
    italic_chars = sum(
        max(1, len(str(span.get("text", "")).strip()))
        for span in usable
        if int(span.get("flags", 0)) & 2
    )
    flags = 0
    if bold_chars > total_chars * 0.5:
        flags |= 16
    if italic_chars > total_chars * 0.5:
        flags |= 2

    bbox = (
        min(float(span["bbox"][0]) for span in usable),
        min(float(span["bbox"][1]) for span in usable),
        max(float(span["bbox"][2]) for span in usable),
        max(float(span["bbox"][3]) for span in usable),
    )
    return GlyphLine(
        text=text,
        bbox=bbox,
        page_index=page_index,
        block_index=block_index,
        line_index=line_index,
        size=size or 10.0,
        font=str(usable[0].get("font", "")),
        flags=flags,
        page_width=page.rect.width,
        page_height=page.rect.height,
        source="text",
    )


def _extract_text_blocks(page: fitz.Page, page_index: int) -> tuple[list[RawBlock], float]:
    # TEXTFLAGS_TEXT omits image blocks from the dict, so measure images through
    # get_image_info() instead of relying on block type 1.
    image_area = 0.0
    try:
        for image in page.get_image_info():
            image_area += _area(image.get("bbox", (0, 0, 0, 0)))
    except Exception:
        pass

    data = page.get_text("dict", flags=fitz.TEXTFLAGS_TEXT)
    blocks: list[RawBlock] = []
    for block_index, block in enumerate(data.get("blocks", [])):
        block_type = block.get("type", 0)
        if block_type == 1:
            continue
        lines: list[GlyphLine] = []
        for line_index, line in enumerate(block.get("lines", [])):
            glyph_line = _line_from_spans(
                line.get("spans", []),
                page,
                page_index,
                block_index,
                line_index,
            )
            if glyph_line is not None:
                lines.append(glyph_line)
        if lines:
            blocks.append(RawBlock.from_lines(lines))
    page_area = max(1.0, page.rect.width * page.rect.height)
    return blocks, min(1.0, image_area / page_area)


def _should_ocr(page: Page, text_chars: int, mode: str, *, edge_page: bool = False) -> bool:
    if mode == "never":
        return False
    if mode == "always":
        return True
    if edge_page and page.image_ratio >= 0.8:
        # Full-page image on the first/last page is almost always a cover or
        # back cover. OCR-ing it only adds cover copy to the book.
        return False
    # Auto mode: only OCR pages that look like a scanned image with almost no
    # usable text layer. This avoids OCR-ing illustration captions in normal books.
    return text_chars < 30 and page.image_ratio >= 0.45


def _parse_ocr_tsv(
    tsv: str,
    page: fitz.Page,
    page_index: int,
    dpi: int,
    min_confidence: float = 15.0,
) -> list[RawBlock]:
    scale = 72.0 / float(dpi)
    words_by_paragraph: dict[tuple[int, int], list[dict]] = {}
    for raw_line in tsv.splitlines():
        fields = raw_line.split("\t")
        if len(fields) != 12:
            continue
        try:
            level = int(fields[0])
            block_num = int(fields[2])
            par_num = int(fields[3])
            line_num = int(fields[4])
            left = float(fields[6])
            top = float(fields[7])
            width = float(fields[8])
            height = float(fields[9])
            confidence = float(fields[10])
        except ValueError:
            continue
        text = fields[11].strip()
        if level != 5 or not text or confidence < min_confidence:
            continue
        words_by_paragraph.setdefault((block_num, par_num), []).append(
            {
                "text": text,
                "line_num": line_num,
                "bbox": (left * scale, top * scale, (left + width) * scale, (top + height) * scale),
            }
        )

    blocks: list[RawBlock] = []
    for (block_num, par_num), words in sorted(
        words_by_paragraph.items(), key=lambda item: (item[0][0], item[0][1])
    ):
        lines_by_num: dict[int, list[dict]] = {}
        for word in words:
            lines_by_num.setdefault(word["line_num"], []).append(word)
        glyph_lines: list[GlyphLine] = []
        for line_num in sorted(lines_by_num):
            line_words = sorted(lines_by_num[line_num], key=lambda word: word["bbox"][0])
            text = ""
            for word in line_words:
                text = smart_join(text, word["text"]) if text else word["text"]
            text = normalize_ocr_text(text)
            text = re.sub(
                r"^(第\s*[0-9零〇一二三四五六七八九十百千万两]+\s*)[重童]$",
                r"\1章",
                text,
            )
            if not text:
                continue
            bbox = (
                min(word["bbox"][0] for word in line_words),
                min(word["bbox"][1] for word in line_words),
                max(word["bbox"][2] for word in line_words),
                max(word["bbox"][3] for word in line_words),
            )
            size = max(7.0, (bbox[3] - bbox[1]) * 0.75)
            glyph_lines.append(
                GlyphLine(
                    text=text,
                    bbox=bbox,
                    page_index=page_index,
                    # Encode Tesseract's paragraph number so paragraph
                    # reconstruction can respect its line grouping.
                    block_index=block_num * 100000 + par_num,
                    line_index=line_num,
                    size=size,
                    font="OCR",
                    flags=0,
                    page_width=page.rect.width,
                    page_height=page.rect.height,
                    source="ocr",
                )
            )
        if glyph_lines:
            blocks.append(RawBlock.from_lines(glyph_lines))
    return blocks


def _ocr_page(
    page: fitz.Page,
    page_index: int,
    *,
    language: str,
    dpi: int,
    psm: int,
    tessdata_dir: str | None = None,
) -> list[RawBlock]:
    if shutil.which("tesseract") is None:
        raise OcrUnavailableError(
            "找不到 tesseract。扫描版 PDF 需要先安装 Tesseract OCR，"
            "并确保 chi_sim / eng 语言包可用。"
        )
    with tempfile.TemporaryDirectory(prefix="pdf2epub-ocr-") as temp_dir:
        image_path = Path(temp_dir) / "page.png"
        pixmap = page.get_pixmap(dpi=dpi, colorspace=fitz.csGRAY, alpha=False)
        pixmap.save(image_path)
        command = [
            "tesseract",
            str(image_path),
            "stdout",
            "-l",
            language,
        ]
        if tessdata_dir:
            command.extend(["--tessdata-dir", tessdata_dir])
        command.extend(
            [
                "--psm",
                str(psm),
                "--dpi",
                str(dpi),
                "-c",
                "tessedit_create_tsv=1",
            ]
        )
        try:
            completed = subprocess.run(
                command,
                check=False,
                capture_output=True,
                text=True,
                timeout=240,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise Pdf2EpubError(f"OCR 失败（第 {page_index + 1} 页）：{exc}") from exc
        if completed.returncode != 0:
            message = (completed.stderr or completed.stdout or "").strip()
            raise Pdf2EpubError(f"OCR 失败（第 {page_index + 1} 页）：{message[:300]}")
        return _parse_ocr_tsv(completed.stdout, page, page_index, dpi)


def _detect_column_split(blocks: list[RawBlock], page_width: float, page_height: float) -> float | None:
    """Return the x coordinate of a two-column gutter, or None for one column."""
    candidates = [
        block
        for block in blocks
        if block.char_count >= 8
        and block.width >= 20
        and block.height >= 6
        and block.y1 > page_height * 0.08
        and block.y0 < page_height * 0.92
    ]
    if len(candidates) < 4 or page_width < 120:
        return None

    split = page_width / 2.0
    crossing = [b for b in candidates if b.x0 < split - 8 and b.x1 > split + 8]
    left = [b for b in candidates if b.x1 <= split + 4]
    right = [b for b in candidates if b.x0 >= split - 4]
    if len(left) < 2 or len(right) < 2:
        return None

    left_chars = sum(block.char_count for block in left)
    right_chars = sum(block.char_count for block in right)
    crossing_chars = sum(block.char_count for block in crossing)
    side_chars = left_chars + right_chars
    if side_chars < 120:
        return None
    if side_chars < (side_chars + crossing_chars) * 0.62:
        return None

    left_max = max(block.x1 for block in left)
    right_min = min(block.x0 for block in right)
    gutter = right_min - left_max
    if gutter < -4 or gutter > page_width * 0.12:
        return None
    if left_max < page_width * 0.33 or right_min > page_width * 0.67:
        return None

    # Each column should be wide enough to be real text, not a marginal note.
    left_widths = sorted(block.width for block in left)
    right_widths = sorted(block.width for block in right)
    if left_widths[len(left_widths) // 2] < page_width * 0.12:
        return None
    if right_widths[len(right_widths) // 2] < page_width * 0.12:
        return None
    return (left_max + right_min) / 2.0


def _order_blocks(
    blocks: list[RawBlock],
    page_width: float,
    page_height: float,
) -> list[RawBlock]:
    if not blocks:
        return []
    split = _detect_column_split(blocks, page_width, page_height)
    if split is None:
        return sorted(blocks, key=lambda block: (round(block.y0, 1), block.x0))

    spanning = [
        block for block in blocks if block.x0 < split - 8 and block.x1 > split + 8
    ]
    spanning_ids = {id(block) for block in spanning}
    column_blocks = [block for block in blocks if id(block) not in spanning_ids]
    for block in column_blocks:
        block.column = 0 if block.center_x < split else 1

    spanning.sort(key=lambda block: (block.y0, block.x0))
    ordered: list[RawBlock] = []
    used: set[int] = set()
    for separator in spanning:
        region = [
            block
            for block in column_blocks
            if id(block) not in used and block.y1 <= separator.y0 + 1.5
        ]
        region.sort(key=lambda block: (block.column, round(block.y0, 1), block.x0))
        ordered.extend(region)
        used.update(id(block) for block in region)
        ordered.append(separator)
        used.add(id(separator))

    rest = [block for block in column_blocks if id(block) not in used]
    rest.sort(key=lambda block: (block.column, round(block.y0, 1), block.x0))
    ordered.extend(rest)
    return ordered


def _read_outline(doc: fitz.Document) -> list[OutlineEntry]:
    try:
        raw_outline = doc.get_toc(simple=True)
    except Exception:
        return []
    entries: list[OutlineEntry] = []
    seen: set[tuple[int, int, str]] = set()
    for item in raw_outline:
        if len(item) < 3:
            continue
        try:
            level, title, page_number = int(item[0]), clean_title(str(item[1])), int(item[2])
        except (TypeError, ValueError):
            continue
        if level < 1 or page_number < 1 or page_number > doc.page_count or not title:
            continue
        page_index = page_number - 1
        key = (level, page_index, normalize_for_match(title))
        if key in seen:
            continue
        seen.add(key)
        entries.append(OutlineEntry(level=level, title=title, page_index=page_index))
    return entries


def extract_pdf(
    path: Path,
    *,
    password: str | None = None,
    ocr_mode: str = "auto",
    ocr_language: str = "chi_sim+eng",
    ocr_dpi: int = 300,
    ocr_psm: int = 4,
    ocr_tessdata_dir: str | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> Document:
    path = Path(path)
    if not path.is_file():
        raise PdfReadError(f"PDF 文件不存在：{path}")
    try:
        doc = fitz.open(path)
    except Exception as exc:
        raise PdfReadError(f"无法打开 PDF：{exc}") from exc

    try:
        if doc.needs_pass:
            if not password or not doc.authenticate(password):
                raise PdfPasswordError("PDF 已加密，请使用 --password 提供正确密码。")
        if doc.page_count == 0:
            raise PdfReadError("PDF 没有可读取的页面。")

        metadata = {
            str(key): normalize_text(str(value))
            for key, value in (doc.metadata or {}).items()
            if value and str(value).strip()
        }
        outline = _read_outline(doc)
        pages: list[Page] = []
        ocr_pages: list[int] = []
        warnings: list[str] = []

        for page_index in range(doc.page_count):
            pdf_page = doc[page_index]
            page = Page(
                index=page_index,
                width=pdf_page.rect.width,
                height=pdf_page.rect.height,
            )
            text_blocks, image_ratio = _extract_text_blocks(pdf_page, page_index)
            page.image_ratio = image_ratio
            text_chars = sum(block.char_count for block in text_blocks)

            if _should_ocr(
                page,
                text_chars,
                ocr_mode,
                edge_page=doc.page_count >= 4 and page_index in {0, doc.page_count - 1},
            ):
                try:
                    ocr_blocks = _ocr_page(
                        pdf_page,
                        page_index,
                        language=ocr_language,
                        dpi=ocr_dpi,
                        psm=ocr_psm,
                        tessdata_dir=ocr_tessdata_dir,
                    )
                    ocr_chars = sum(block.char_count for block in ocr_blocks)
                    # A scanned part-divider page may contain only a four-character
                    # title. Do not reject OCR merely because it is short.
                    required_chars = 1 if text_chars < 10 else max(5, text_chars // 3)
                    if ocr_blocks and (ocr_mode == "always" or ocr_chars >= required_chars):
                        text_blocks = ocr_blocks
                        page.ocr = True
                        ocr_pages.append(page_index + 1)
                    elif ocr_mode == "always":
                        warnings.append(f"第 {page_index + 1} 页 OCR 未识别出文字，保留原文本层。")
                except OcrUnavailableError:
                    raise
                except Pdf2EpubError as exc:
                    if ocr_mode == "always":
                        warnings.append(str(exc))
                    else:
                        warnings.append(str(exc) + " 已跳过该页 OCR。")

            page.blocks = _order_blocks(text_blocks, page.width, page.height)
            pages.append(page)
            if progress is not None:
                progress(page_index + 1, doc.page_count)

        return Document(
            source_path=path,
            page_count=doc.page_count,
            pages=pages,
            metadata=metadata,
            outline=outline,
            ocr_pages=ocr_pages,
            warnings=warnings,
        )
    finally:
        doc.close()
