"""End-to-end conversion orchestration and JSON reporting."""

from __future__ import annotations

import json
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .clean import analyze_document
from .epub import write_epub
from .extract import Pdf2EpubError, extract_pdf
from .model import Book, Document
from .structure import build_book


class OutputExistsError(Exception):
    pass


@dataclass(slots=True)
class ConversionOptions:
    title: str | None = None
    author: str | None = None
    language: str | None = None
    identifier: str | None = None
    password: str | None = None
    ocr_mode: str = "auto"
    ocr_language: str = "chi_sim+eng"
    ocr_dpi: int = 300
    ocr_psm: int = 4
    ocr_tessdata_dir: str | None = None
    keep_publication_info: bool = False
    css_extra: str = ""
    overwrite: bool = False
    dry_run: bool = False
    progress: Callable[[int, int], None] | None = None


@dataclass(slots=True)
class ConversionResult:
    book: Book
    document: Document
    output_path: Path | None
    report: dict[str, Any]
    elapsed_seconds: float


def _dropped_summary(document: Document) -> tuple[dict[str, int], list[dict[str, Any]]]:
    counts: Counter[str] = Counter()
    examples: list[dict[str, Any]] = []
    for page in document.pages:
        for reason, text in page.dropped:
            counts[reason] += 1
            if len(examples) < 40:
                examples.append(
                    {
                        "page": page.number,
                        "reason": reason,
                        "text": text,
                    }
                )
    return dict(sorted(counts.items())), examples


def build_report(
    document: Document,
    book: Book,
    *,
    input_path: Path,
    output_path: Path | None,
    options: ConversionOptions,
    elapsed_seconds: float,
) -> dict[str, Any]:
    dropped_counts, dropped_examples = _dropped_summary(document)
    pages = []
    for page in document.pages:
        pages.append(
            {
                "page": page.number,
                "class": page.page_class,
                "characters": page.char_count,
                "ocr": page.ocr,
                "image_ratio": round(page.image_ratio, 3),
                "dropped": dict(sorted(page.dropped_counts.items())),
            }
        )

    chapters = []
    for index, chapter in enumerate(book.chapters, start=1):
        chapters.append(
            {
                "index": index,
                "title": chapter.title,
                "start_page": chapter.start_page + 1,
                "end_page": chapter.end_page + 1,
                "characters": chapter.char_count,
                "paragraphs": sum(
                    1 for block in chapter.blocks if block.kind == "paragraph"
                ),
                "source": chapter.source,
            }
        )

    return {
        "source": str(input_path),
        "output": str(output_path) if output_path else None,
        "dry_run": options.dry_run,
        "elapsed_seconds": round(elapsed_seconds, 3),
        "book": {
            "title": book.title,
            "author": book.author,
            "language": book.language,
            "identifier": book.identifier,
            "chapters": len(book.chapters),
            "characters": book.char_count,
        },
        "settings": {
            "ocr_mode": options.ocr_mode,
            "ocr_language": options.ocr_language,
            "ocr_dpi": options.ocr_dpi,
            "ocr_psm": options.ocr_psm,
            "ocr_tessdata_dir": options.ocr_tessdata_dir,
            "keep_publication_info": options.keep_publication_info,
        },
        "stats": {
            "pages": document.page_count,
            "ocr_pages": document.ocr_pages,
            "page_classes": dict(
                sorted(Counter(page.page_class for page in document.pages).items())
            ),
            "dropped_lines": dropped_counts,
            "body_font_size": round(document.body_size, 2),
            "paragraphs": sum(
                1 for block in document.text_blocks if block.kind == "paragraph"
            ),
        },
        "chapters": chapters,
        "pages": pages,
        "dropped_examples": dropped_examples,
        "warnings": document.warnings,
    }


def convert_pdf(
    input_path: str | Path,
    output_path: str | Path | None,
    *,
    options: ConversionOptions | None = None,
) -> ConversionResult:
    options = options or ConversionOptions()
    input_path = Path(input_path).expanduser().resolve()
    if output_path is None:
        output_path = input_path.with_suffix(".epub")
    output_path = Path(output_path).expanduser().resolve()
    if output_path == input_path:
        raise Pdf2EpubError("输出文件不能与输入 PDF 相同，请换一个输出路径。")
    if output_path.exists() and not options.overwrite and not options.dry_run:
        raise OutputExistsError(
            f"输出文件已存在：{output_path}（使用 --overwrite 覆盖）"
        )

    started = time.monotonic()
    document = extract_pdf(
        input_path,
        password=options.password,
        ocr_mode=options.ocr_mode,
        ocr_language=options.ocr_language,
        ocr_dpi=options.ocr_dpi,
        ocr_psm=options.ocr_psm,
        ocr_tessdata_dir=options.ocr_tessdata_dir,
        progress=options.progress,
    )
    document = analyze_document(
        document,
        keep_publication_info=options.keep_publication_info,
    )
    book = build_book(
        document,
        title=options.title,
        author=options.author,
        language=options.language,
        identifier=options.identifier,
        css_extra=options.css_extra,
        keep_publication_info=options.keep_publication_info,
    )
    if not options.dry_run:
        write_epub(book, output_path)
    elapsed = time.monotonic() - started
    report = build_report(
        document,
        book,
        input_path=input_path,
        output_path=None if options.dry_run else output_path,
        options=options,
        elapsed_seconds=elapsed,
    )
    return ConversionResult(
        book=book,
        document=document,
        output_path=None if options.dry_run else output_path,
        report=report,
        elapsed_seconds=elapsed,
    )


def write_report(report: dict[str, Any], path: str | Path) -> Path:
    path = Path(path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return path


def format_summary(result: ConversionResult) -> str:
    book = result.book
    document = result.document
    dropped = sum(len(page.dropped) for page in document.pages)
    lines = [
        f"书名：{book.title}",
        f"作者：{book.author or '（未提供）'}",
        f"语言：{book.language}",
        f"页数：{document.page_count}  |  章节：{book.chapter_count}  |  "
        f"字符：{book.char_count}",
        f"清理：移除 {dropped} 行页眉、页码、版权/出版信息等噪声",
    ]
    if document.ocr_pages:
        lines.append(f"OCR：第 {', '.join(map(str, document.ocr_pages))} 页")
    if result.output_path:
        lines.append(f"输出：{result.output_path}")
    if document.warnings:
        lines.append(f"警告：{len(document.warnings)} 条（详见报告）")
    return "\n".join(lines)
