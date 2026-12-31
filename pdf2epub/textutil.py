"""Text normalisation, joining and lightweight line classification."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

_CJK_RANGES = (
    (0x3400, 0x4DBF),    # CJK Extension A
    (0x4E00, 0x9FFF),    # CJK Unified Ideographs
    (0xF900, 0xFAFF),    # CJK Compatibility Ideographs
    (0x20000, 0x2FA1F),  # CJK Extensions B-F
)
_KANA_RANGES = ((0x3040, 0x30FF), (0x31F0, 0x31FF))
_HANGUL_RANGES = ((0xAC00, 0xD7AF), (0x1100, 0x11FF))

CJK_PUNCTUATION = "，。！？；：、（）【】《》〈〉「」『』“”‘’…—～·"

_OPENING_PUNCTUATION = "（【《〈「『“‘([{"
_CLOSING_PUNCTUATION = "）】》〉」』”’）}],.!?;:，。！？；：、"

_TERMINAL_PUNCTUATION = "。！？.!?；;…"

_COMPOUND_PREFIXES = {
    "all", "anti", "co", "cross", "ex", "full", "half", "high", "in",
    "inter", "long", "low", "multi", "non", "open", "out", "over", "part",
    "post", "pre", "re", "self", "semi", "short", "sub", "super", "un",
    "under", "up", "well",
}
_COMPOUND_SUFFIXES = {
    "based", "driven", "free", "led", "level", "like", "making", "only",
    "oriented", "quality", "scale", "term", "time", "wide", "year",
}

_PAGE_NUMBER_RE = re.compile(
    r"^\s*(?:[-–—·•]\s*)?(?:\d{1,4}|[ivxlcdm]{1,7})(?:\s*[-–—·•])?\s*$",
    re.IGNORECASE,
)
_PAGE_NUMBER_CN_RE = re.compile(
    r"^\s*(?:第\s*)?\d{1,4}\s*页(?:\s*(?:/|共)\s*\d+\s*页?)?\s*$"
)
_PAGE_NUMBER_EN_RE = re.compile(
    r"^\s*(?:page|p\.)\s*\d{1,4}(?:\s*(?:of|/)\s*\d+)?\s*$",
    re.IGNORECASE,
)
_PAGE_NUMBER_FRACTION_RE = re.compile(r"^\s*\d{1,4}\s*/\s*\d{1,4}\s*$")

_BOILERPLATE_PATTERNS = [
    re.compile(r"^\s*ISBN(?:-1[03])?\s*[:：\-]?\s*[\dXx][\dXx\-\s]{5,}$", re.I),
    re.compile(r"^\s*ISSN\s*[:：\-]?\s*[\dXx][\dXx\-\s]{5,}$", re.I),
    re.compile(r"^\s*图书在版编目\s*[（(]?\s*CIP\s*[)）]?\s*数据", re.I),
    re.compile(r"^\s*CIP\s*数据", re.I),
    re.compile(r"^\s*版权所有(?:\s*[·•]?\s*侵权必究)?\s*$", re.I),
    re.compile(r"^\s*All\s+rights\s+reserved\.?\s*$", re.I),
    re.compile(r"^\s*Copyright\s*(?:©|\(c\))?\s*\d{4}\b.*$", re.I),
    re.compile(r"^\s*©\s*\d{4}\b.*$"),
    re.compile(
        r"^\s*(?:出版发行|出版人|出品人|监制|责任编辑|执行编辑|策划编辑|"
        r"营销编辑|封面设计|版式设计|责任校对|责任印制|开本|印张|字数|"
        r"版次|印次|定价|书号|印刷|装帧|投稿邮箱|团购电话|地址|邮编|"
        r"电话|传真|网址|电子邮箱|E-?mail|Email)\s*[:：]",
        re.I,
    ),
    re.compile(r"^\s*定价\s*[:：]?\s*[¥￥]?\s*\d+(?:\.\d+)?\s*元?", re.I),
    re.compile(r"^\s*[¥￥]\s*\d+(?:\.\d+)?\s*元?\s*$"),
    re.compile(r"^\s*(?:出版社|出版公司|出版集团)\s*[:：]", re.I),
    re.compile(
        r"^\s*(?:扫一扫|扫描二维码|扫码|关注公众号|关注我们|更多好书|"
        r"推荐阅读|新书推荐|购书链接|购买方式|图书推荐)",
        re.I,
    ),
    re.compile(r"^\s*(?:https?://|www\.)\S+\s*$", re.I),
    re.compile(r"^\s*\S+@\S+\.\S+\s*$"),
    re.compile(r"^\s*(?:本书如有|如有印装|装帧质量问题).*$", re.I),
    re.compile(r"^\s*第\s*\d+\s*页\s*(?:共\s*\d+\s*页)?\s*$"),
    re.compile(
        r"^\s*(?:Downloaded\s+from|仅供个人(?:学习|阅读|交流)|内部资料|"
        r"免费赠阅|请勿传播|禁止转载|试读章节).*$",
        re.I,
    ),
    re.compile(r"^\s*arXiv:\s*\d{4}\.\d{4,5}(?:v\d+)?\b.*$", re.I),
    re.compile(r"^\s*(?:荒島書店|荒岛书店|吃岛书店)\s*$"),
]

_TOC_HEADING_RE = re.compile(r"^\s*(?:目\s*录|contents|table\s+of\s+contents)\s*$", re.I)
_TOC_LEADER_RE = re.compile(r"(?:\.{3,}|…{2,}|·{4,}|\.{2,}\s*)\s*\d{1,4}\s*$")


def is_cjk_char(char: str) -> bool:
    codepoint = ord(char)
    return any(start <= codepoint <= end for start, end in _CJK_RANGES)


def is_kana_char(char: str) -> bool:
    codepoint = ord(char)
    return any(start <= codepoint <= end for start, end in _KANA_RANGES)


def is_hangul_char(char: str) -> bool:
    codepoint = ord(char)
    return any(start <= codepoint <= end for start, end in _HANGUL_RANGES)


def is_cjk_like(char: str) -> bool:
    return is_cjk_char(char) or is_kana_char(char) or is_hangul_char(char)


def is_cjk_punctuation(char: str) -> bool:
    return char in CJK_PUNCTUATION


def has_cjk(text: str) -> bool:
    return any(is_cjk_like(char) for char in text)


def count_cjk(text: str) -> int:
    return sum(1 for char in text if is_cjk_like(char))


def visible_chars(text: str) -> int:
    return sum(1 for char in text if not char.isspace())


def normalize_text(text: str) -> str:
    """NFC-normalise a line and remove invisible / control characters."""
    text = unicodedata.normalize("NFC", text)
    text = text.replace("\u00ad", "")  # soft hyphen
    text = text.replace("\u200b", "").replace("\u200c", "").replace("\u200d", "")
    text = text.replace("\ufeff", "").replace("\u2060", "")
    text = text.replace("\u00a0", " ").replace("\u3000", " ")
    text = "".join(
        char for char in text
        if char in "\n\t" or unicodedata.category(char)[0] != "C"
    )
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def clean_spaces_between_cjk(text: str) -> str:
    """Remove extraction artefacts such as ``中 文`` while keeping Latin word spaces."""
    # Space between two CJK characters.
    text = re.sub(
        r"(?<=[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af])"
        r"[ \t]+"
        r"(?=[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af])",
        "",
        text,
    )
    # Space before or after CJK punctuation.
    punctuation = re.escape(CJK_PUNCTUATION)
    text = re.sub(rf"(?<=[{punctuation}])[ \t]+", "", text)
    text = re.sub(rf"[ \t]+(?=[{punctuation}])", "", text)
    text = re.sub(
        r"(?<=[”’」』）】》〉])[ \t]+(?=[\u3400-\u9fff])",
        "",
        text,
    )
    return text


def smart_join(left: str, right: str) -> str:
    """Join two fragments that belong to the same logical line."""
    left = left.rstrip()
    right = right.lstrip()
    if not left:
        return right
    if not right:
        return left

    if left.endswith("-") and right[0].islower():
        prefix = re.search(r"([A-Za-z]+)-$", left)
        suffix = re.match(r"([A-Za-z]+)", right)
        if prefix and suffix:
            if (
                prefix.group(1).lower() in _COMPOUND_PREFIXES
                or suffix.group(1).lower() in _COMPOUND_SUFFIXES
            ):
                return left + right
            return left[:-1] + right
        return left[:-1] + right

    if is_cjk_like(left[-1]) and is_cjk_like(right[0]):
        return left + right
    if left[-1] in CJK_PUNCTUATION and is_cjk_like(right[0]):
        return left + right
    if is_cjk_like(left[-1]) and right[0] in CJK_PUNCTUATION:
        return left + right
    if left[-1] in CJK_PUNCTUATION and right[0] in _OPENING_PUNCTUATION:
        return left + right
    if left[-1] in _OPENING_PUNCTUATION:
        return left + right
    if right[0] in _CLOSING_PUNCTUATION:
        return left + right
    if left[-1] in "/-–—" and (right[0].isalnum() or is_cjk_like(right[0])):
        return left + right
    return left + " " + right


def join_lines(lines: list[str]) -> str:
    result = ""
    for line in lines:
        line = normalize_text(line)
        if not line:
            continue
        if not result:
            result = line
        else:
            result = smart_join(result, line)
    return clean_spaces_between_cjk(result)


def ends_sentence(text: str) -> bool:
    stripped = text.rstrip().rstrip("”’」』）)]】》〉")
    return bool(stripped) and stripped[-1] in _TERMINAL_PUNCTUATION


def starts_like_new_paragraph(text: str) -> bool:
    return bool(
        re.match(
            r"^\s*(?:[•·▪◦●■□◆◇※]\s*|[-*]\s+|"
            r"\(?\d{1,3}[.)、]\s+|"
            r"[（(][一二三四五六七八九十百千万零〇两\d]{1,4}[)）]\s*|"
            r"[一二三四五六七八九十百千万零〇两]{1,4}[、.．]\s*)",
            text,
        )
    )


def is_page_number(text: str, *, allow_roman: bool = True) -> bool:
    text = normalize_text(text)
    if not text or len(text) > 24:
        return False
    if _PAGE_NUMBER_CN_RE.match(text) or _PAGE_NUMBER_EN_RE.match(text):
        return True
    if _PAGE_NUMBER_FRACTION_RE.match(text):
        return True
    if _PAGE_NUMBER_RE.match(text):
        if allow_roman:
            return True
        return any(char.isdigit() for char in text)
    return False


def is_boilerplate_line(text: str) -> bool:
    text = normalize_text(text)
    if not text or len(text) > 180:
        return False
    return any(pattern.match(text) for pattern in _BOILERPLATE_PATTERNS)


def is_toc_heading(text: str) -> bool:
    return bool(_TOC_HEADING_RE.match(normalize_text(text)))


def is_toc_entry(text: str) -> bool:
    text = normalize_text(text)
    return bool(
        _TOC_LEADER_RE.search(text)
        or re.match(r"^.{1,60}?\s{2,}\d{1,4}\s*$", text)
    )


def looks_like_toc_page(lines: list[str]) -> bool:
    if not lines:
        return False
    for line in lines[:8]:
        if is_toc_heading(line):
            return True
    entries = sum(1 for line in lines if is_toc_entry(line))
    return entries >= max(4, int(len(lines) * 0.25))


_PUBLICATION_TAIL_PATTERNS = [
    re.compile(
        r"Jacques\s+Lacan\s*,\s*by\s+[^,\n]{1,80}\s*,?\s*ISBN\s*[:：]?\s*[\dXx-]{8,}",
        re.IGNORECASE,
    ),
    re.compile(r"\bISBN\s*[:：]?\s*[\dXx-]{8,}", re.IGNORECASE),
    re.compile(r"\bAll\s+Rights\s+Reserved\b", re.IGNORECASE),
    re.compile(r"\bAuthori[sz]ed\s+translation\b", re.IGNORECASE),
    re.compile(r"本书原版.{0,120}?授权翻译出版", re.IGNORECASE),
    re.compile(r"版权所有\s*[,，]?\s*侵权必究", re.IGNORECASE),
    re.compile(r"\bChongqing\s+University\s+Press\s+is\s+authorized\b", re.IGNORECASE),
    re.compile(r"\bNo\s+part\s+of\s+the\s+publication\s+may\s+be\b", re.IGNORECASE),
    re.compile(r"Copyright\s*(?:©|\(c\))?\s*\d{4}", re.IGNORECASE),
    re.compile(r"本书中文简体翻译版授权", re.IGNORECASE),
    re.compile(r"版贸核渝字", re.IGNORECASE),
    re.compile(r"Copies\s+of\s+this\s+book\s+sold", re.IGNORECASE),
    re.compile(r"本书封面贴有", re.IGNORECASE),
    re.compile(r"封面设计\s*[:：]", re.IGNORECASE),
]


def strip_publication_tail(text: str) -> str:
    """Remove a copyright/imprint block glued to the end of a body paragraph."""
    earliest: int | None = None
    for pattern in _PUBLICATION_TAIL_PATTERNS:
        match = pattern.search(text)
        if match is not None and (earliest is None or match.start() < earliest):
            earliest = match.start()
    if earliest is None:
        return text
    return text[:earliest].rstrip(" ,，;；:：-—")


def normalize_ocr_text(text: str) -> str:
    """Tidy the punctuation habits of Tesseract's Chinese model."""
    text = normalize_text(text)
    # Remove spaces around punctuation that clearly belongs to Chinese text.
    text = re.sub(r"\s+([,;:?!，。！？；：、])", r"\1", text)
    text = re.sub(r"([,;:?!，。！？；：、])\s+", r"\1", text)
    replacements = {
        ",": "，",
        ";": "；",
        ":": "：",
        "?": "？",
        "!": "！",
    }
    def replace_punctuation(match: re.Match[str]) -> str:
        char = match.group(0)
        return replacements.get(char, char)

    text = re.sub(
        r"(?<=[\u3400-\u9fff])\s*([,;:?!])\s*",
        replace_punctuation,
        text,
    )
    # Tesseract often renders the Chinese name separator as an ASCII full stop.
    text = re.sub(
        r"(?<=[\u3400-\u9fff])\s*\.\s*(?=[\u3400-\u9fff])",
        "·",
        text,
    )
    return clean_spaces_between_cjk(text)


def normalize_for_match(text: str) -> str:
    """Normalise a line for comparing running headers and outline titles."""
    text = unicodedata.normalize("NFKC", text).lower()
    text = re.sub(r"\d+", "#", text)
    text = re.sub(r"[\s\u00a0]+", "", text)
    text = re.sub(r"[·•.．…\-–—_|/\\]+", "", text)
    return text.strip()


def normalize_title_key(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    text = re.sub(r"[\s\u00a0]+", "", text)
    text = re.sub(r"[，。！？；：、,.!?;:（）()【】\[\]《》<>“”\"'‘’·•…—–_\-|/\\]+", "", text)
    return text


def clean_title(text: str) -> str:
    text = normalize_text(text)
    text = text.replace("\n", " ")
    text = re.sub(r"\s+", " ", text).strip(" ._-—–")
    # Scanned books may append an ASCII title such as "示例书=example title".
    if "=" in text:
        left, right = text.split("=", 1)
        if has_cjk(left) and re.fullmatch(r"[\x00-\x7f ]+", right):
            text = left.strip()
    return text


def clean_author(text: str) -> str:
    text = normalize_text(text).replace("\n", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return text


def format_heading(text: str) -> str:
    """Make a display title such as ``第一章起点`` read as ``第一章 起点``."""
    text = clean_title(text)
    text = re.sub(
        r"^(第\s*[0-9零〇一二三四五六七八九十百千万两]+\s*(?:部分|章节|[章节卷部篇回集]))\s*",
        r"\1 ",
        text,
    )
    text = re.sub(
        r"^((?:chapter|part|book)\s+(?:\d+|[ivxlcdm]+|one|two|three|four|five|"
        r"six|seven|eight|nine|ten|eleven|twelve))\s*(?=[^\s])",
        r"\1 ",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"^(前言|序言|自序|译序|推荐序|导读|导言|导论|绪论|引言|楔子|序幕|"
        r"后记|尾声|跋|附录|致谢|参考文献|译后记|编后记|写在前面|编者的话|"
        r"译者的话|致读者)(?=\S)",
        r"\1 ",
        text,
    )
    return text.strip()


def title_from_filename(path: Path) -> str:
    stem = path.stem
    stem = re.sub(r"[_]+", " ", stem)
    stem = re.sub(r"\s+", " ", stem).strip()
    return stem or "未命名"


def guess_language(text: str, fallback: str = "zh-CN") -> str:
    if not text:
        return fallback
    cjk = sum(1 for char in text if is_cjk_char(char))
    kana = sum(1 for char in text if is_kana_char(char))
    hangul = sum(1 for char in text if is_hangul_char(char))
    latin = sum(1 for char in text if "a" <= char.lower() <= "z")
    if kana and kana + cjk > latin * 0.3:
        return "ja"
    if hangul and hangul > latin * 0.3:
        return "ko"
    if cjk and cjk >= latin * 0.25:
        return "zh-CN"
    return "en"


def is_bad_metadata_value(value: str, *, kind: str = "title") -> bool:
    value = normalize_text(value)
    if not value:
        return True
    lowered = value.lower().strip()
    bad = {
        "unknown", "untitled", "no title", "document", "microsoft word",
        "administrator", "user", "owner", "author", "none", "null",
        "acrobat pdfmaker", "pdf", "ebook", "book",
    }
    if lowered in bad:
        return True
    if lowered.startswith("microsoft word -") or lowered.startswith("untitled-"):
        return True
    if re.match(r"^arxiv:\s*\d", lowered):
        return True
    if re.fullmatch(r"[\d\W_]+", value):
        return True
    if len(value) > 300:
        return True
    if kind == "author" and len(value) > 100:
        return True
    return False
