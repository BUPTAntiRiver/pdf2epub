"""Shared data structures used across extraction, cleaning and EPUB writing."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

BBox = tuple[float, float, float, float]
BlockKind = Literal["paragraph", "heading", "list"]
PageClass = Literal["content", "blank", "toc", "publication", "image"]


@dataclass(slots=True)
class GlyphLine:
    """One physical line of text on a PDF page."""

    text: str
    bbox: BBox
    page_index: int
    block_index: int
    line_index: int
    size: float
    font: str
    flags: int
    page_width: float
    page_height: float
    source: Literal["text", "ocr"] = "text"

    @property
    def x0(self) -> float:
        return self.bbox[0]

    @property
    def y0(self) -> float:
        return self.bbox[1]

    @property
    def x1(self) -> float:
        return self.bbox[2]

    @property
    def y1(self) -> float:
        return self.bbox[3]

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def height(self) -> float:
        return max(0.0, self.y1 - self.y0)

    @property
    def center_x(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def center_y(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def bold(self) -> bool:
        # PyMuPDF span flags: bit 4 means bold.
        return bool(self.flags & 16)

    @property
    def italic(self) -> bool:
        # PyMuPDF span flags: bit 1 means italic.
        return bool(self.flags & 2)

    @property
    def char_count(self) -> int:
        return sum(1 for char in self.text if not char.isspace())

    @property
    def in_top_margin(self) -> bool:
        return self.y1 <= self.page_height * 0.17

    @property
    def in_bottom_margin(self) -> bool:
        return self.y0 >= self.page_height * 0.86


@dataclass(slots=True)
class RawBlock:
    """A group of physical lines, usually one paragraph or one heading."""

    page_index: int
    bbox: BBox
    lines: list[GlyphLine] = field(default_factory=list)
    column: int = 0
    source: Literal["text", "ocr"] = "text"

    @classmethod
    def from_lines(cls, lines: list[GlyphLine]) -> "RawBlock":
        xs0 = min(line.x0 for line in lines)
        ys0 = min(line.y0 for line in lines)
        xs1 = max(line.x1 for line in lines)
        ys1 = max(line.y1 for line in lines)
        return cls(
            page_index=lines[0].page_index,
            bbox=(xs0, ys0, xs1, ys1),
            lines=sorted(lines, key=lambda line: (round(line.y0, 1), line.x0)),
            source=lines[0].source,
        )

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)

    @property
    def x0(self) -> float:
        return self.bbox[0]

    @property
    def y0(self) -> float:
        return self.bbox[1]

    @property
    def x1(self) -> float:
        return self.bbox[2]

    @property
    def y1(self) -> float:
        return self.bbox[3]

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def height(self) -> float:
        return max(0.0, self.y1 - self.y0)

    @property
    def center_x(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def center_y(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def char_count(self) -> int:
        return sum(line.char_count for line in self.lines)

    @property
    def line_count(self) -> int:
        return len(self.lines)

    @property
    def size(self) -> float:
        total = sum(line.char_count for line in self.lines)
        if not total:
            return max((line.size for line in self.lines), default=0.0)
        return sum(line.size * line.char_count for line in self.lines) / total

    @property
    def max_size(self) -> float:
        return max((line.size for line in self.lines), default=0.0)

    @property
    def bold_ratio(self) -> float:
        total = sum(line.char_count for line in self.lines)
        if not total:
            return 0.0
        return sum(line.char_count for line in self.lines if line.bold) / total

    @property
    def is_bold(self) -> bool:
        return self.bold_ratio >= 0.6


@dataclass(slots=True)
class Page:
    index: int
    width: float
    height: float
    blocks: list[RawBlock] = field(default_factory=list)
    image_ratio: float = 0.0
    ocr: bool = False
    page_class: PageClass = "content"
    dropped: list[tuple[str, str]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def number(self) -> int:
        """One-based page number for humans and reports."""
        return self.index + 1

    @property
    def text(self) -> str:
        return "\n".join(block.text for block in self.blocks)

    @property
    def char_count(self) -> int:
        return sum(block.char_count for block in self.blocks)

    @property
    def dropped_counts(self) -> Counter[str]:
        return Counter(reason for reason, _text in self.dropped)


@dataclass(slots=True)
class OutlineEntry:
    level: int
    title: str
    page_index: int


@dataclass(slots=True)
class Document:
    source_path: Path
    page_count: int
    pages: list[Page]
    metadata: dict[str, str] = field(default_factory=dict)
    outline: list[OutlineEntry] = field(default_factory=list)
    ocr_pages: list[int] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    text_blocks: list["TextBlock"] = field(default_factory=list)
    body_size: float = 0.0


@dataclass(slots=True)
class TextBlock:
    kind: BlockKind
    text: str
    level: int = 0
    page_index: int = 0
    line_count: int = 1
    size: float = 0.0
    bold: bool = False
    centered: bool = False
    is_footnote: bool = False
    note_page: int = 0
    note_number: int = 0
    note_id: str = ""
    backlink: str = ""

    @property
    def char_count(self) -> int:
        return sum(1 for char in self.text if not char.isspace())


@dataclass(slots=True)
class Chapter:
    title: str
    blocks: list[TextBlock]
    start_page: int
    end_page: int
    source: str = "heading"

    @property
    def char_count(self) -> int:
        return sum(block.char_count for block in self.blocks)


@dataclass(slots=True)
class Book:
    title: str
    author: str
    language: str
    chapters: list[Chapter]
    source_path: Path
    identifier: str = ""
    subtitle: str = ""
    description: str = ""
    css_extra: str = ""
    generated_at: str = ""

    @property
    def char_count(self) -> int:
        return sum(chapter.char_count for chapter in self.chapters)

    @property
    def chapter_count(self) -> int:
        return len(self.chapters)
