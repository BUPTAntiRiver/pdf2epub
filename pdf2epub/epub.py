"""Write a clean EPUB 3 book using a fixed XHTML/CSS template."""

from __future__ import annotations

import html
import os
import re
import tempfile
import zipfile
from pathlib import Path
from string import Template

from . import __version__
from .model import Book, TextBlock

_TEMPLATE_DIR = Path(__file__).with_name("templates")
_SCENE_BREAK_RE = re.compile(r"^\s*(?:[*＊·•—–\-]\s*){3,}$")
_NOTE_REF_RE = re.compile("\ue000([^\ue001]+)\ue001(\\d+)\ue002")
_NAV_TITLES = {
    "zh": "目录",
    "ja": "目次",
    "ko": "목차",
    "en": "Contents",
}


def _escape(text: str) -> str:
    return html.escape(text, quote=False)


def _attr(text: str) -> str:
    return html.escape(str(text), quote=True)


def _body_class(language: str) -> str:
    base = (language or "zh").split("-")[0].lower()
    if base not in {"zh", "ja", "ko", "en"}:
        base = "en"
    return f"lang-{base}"


def _nav_title(language: str) -> str:
    return _NAV_TITLES.get((language or "zh").split("-")[0].lower(), "Contents")


def _render_text(text: str) -> str:
    escaped = _escape(text)

    def replace_ref(match: re.Match[str]) -> str:
        note_id = _attr(match.group(1))
        number = match.group(2)
        return (
            f'<a class="fn-ref" epub:type="noteref" '
            f'href="#{note_id}" id="fnref-{note_id}">{number}</a>'
        )

    return _NOTE_REF_RE.sub(replace_ref, escaped)


def _render_block(block: TextBlock) -> str:
    text = _render_text(block.text.strip())
    page = block.note_page or (block.page_index + 1)

    if block.is_footnote and block.note_id:
        backlink = _attr(block.backlink)
        if block.note_number and backlink:
            number = (
                f'<a class="fn-num" href="{backlink}" '
                f'aria-label="返回正文">{block.note_number}</a> '
            )
            back = (
                f' <a class="fn-back" href="{backlink}" '
                f'aria-label="返回正文">↩</a>'
            )
        else:
            number = (
                f'<span class="fn-num">{block.note_number}</span> '
                if block.note_number
                else ""
            )
            back = ""
        return (
            f'    <aside class="footnote" id="{_attr(block.note_id)}" '
            f'epub:type="footnote" role="doc-footnote"><p>{number}{text}'
            f'{back}</p></aside>'
        )

    if not text:
        return ""
    if block.kind == "heading":
        tag = f"h{min(max(block.level, 2), 3)}"
        return f"    <{tag}>{text}</{tag}>"
    if _SCENE_BREAK_RE.match(block.text.strip()):
        return '    <hr class="scene-break"/>'
    cls = "footnote" if block.is_footnote else ("list" if block.kind == "list" else "")
    class_attr = f' class="{cls}"' if cls else ""
    return f"    <p{class_attr}>{text}</p>"


def _render_chapter_body(blocks: list[TextBlock]) -> str:
    rendered = [line for block in blocks if (line := _render_block(block))]
    return "\n".join(rendered)


def _read_template(name: str) -> str:
    path = _TEMPLATE_DIR / name
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise RuntimeError(f"无法读取 EPUB 模板：{path}") from exc


def _chapter_document(book: Book, title: str, blocks: list[TextBlock]) -> str:
    template = Template(_read_template("chapter.xhtml"))
    return template.substitute(
        language=_attr(book.language),
        body_class=_body_class(book.language),
        title=_escape(title),
        body=_render_chapter_body(blocks),
    )


def _titlepage_document(book: Book) -> str:
    template = Template(_read_template("titlepage.xhtml"))
    author_block = ""
    if book.author:
        author_block = f'<p class="book-author">{_escape(book.author)}</p>'
    return template.substitute(
        language=_attr(book.language),
        body_class=_body_class(book.language),
        title=_escape(book.title),
        author_block=author_block,
    )


def _nav_document(book: Book) -> str:
    nav_title = _escape(_nav_title(book.language))
    items = "\n".join(
        f'      <li><a href="chapter-{index:03d}.xhtml">{_escape(chapter.title)}</a></li>'
        for index, chapter in enumerate(book.chapters, start=1)
    )
    return f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE html>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{_attr(book.language)}" lang="{_attr(book.language)}">
<head>
  <meta charset="utf-8"/>
  <title>{nav_title}</title>
  <link rel="stylesheet" type="text/css" href="styles.css"/>
</head>
<body class="nav-page {_body_class(book.language)}">
  <nav epub:type="toc" id="toc">
    <h1>{nav_title}</h1>
    <ol>
{items}
    </ol>
  </nav>
  <nav epub:type="landmarks" id="landmarks" hidden="hidden">
    <ol>
      <li><a epub:type="titlepage" href="titlepage.xhtml">{_escape(book.title)}</a></li>
      <li><a epub:type="bodymatter" href="chapter-001.xhtml">{_escape(book.chapters[0].title)}</a></li>
    </ol>
  </nav>
</body>
</html>
"""


def _ncx_document(book: Book) -> str:
    nav_points = []
    for index, chapter in enumerate(book.chapters, start=1):
        nav_points.append(
            f"""    <navPoint id="navPoint-{index}" playOrder="{index}">
      <navLabel><text>{_escape(chapter.title)}</text></navLabel>
      <content src="chapter-{index:03d}.xhtml"/>
    </navPoint>"""
        )
    points = "\n".join(nav_points)
    doc_author = (
        f"  <docAuthor><text>{_escape(book.author)}</text></docAuthor>"
        if book.author
        else ""
    )
    return f"""<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE ncx PUBLIC "-//NISO//DTD ncx 2005-1//EN" "http://www.daisy.org/z3986/2005/ncx-2005-1.dtd">
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1" xml:lang="{_attr(book.language)}">
  <head>
    <meta name="dtb:uid" content="{_attr(book.identifier)}"/>
    <meta name="dtb:depth" content="1"/>
    <meta name="dtb:totalPageCount" content="0"/>
    <meta name="dtb:maxPageNumber" content="0"/>
  </head>
  <docTitle><text>{_escape(book.title)}</text></docTitle>
{doc_author}
  <navMap>
{points}
  </navMap>
</ncx>
"""


def _opf_document(book: Book) -> str:
    creator = ""
    if book.author:
        creator = f"\n    <dc:creator>{_escape(book.author)}</dc:creator>"
    description = ""
    if book.description:
        description = f"\n    <dc:description>{_escape(book.description)}</dc:description>"

    manifest_items = [
        '    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '    <item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
        '    <item id="styles" href="styles.css" media-type="text/css"/>',
        '    <item id="titlepage" href="titlepage.xhtml" media-type="application/xhtml+xml"/>',
    ]
    spine_items = ['    <itemref idref="titlepage"/>']
    for index in range(1, len(book.chapters) + 1):
        manifest_items.append(
            f'    <item id="chapter-{index:03d}" href="chapter-{index:03d}.xhtml" '
            f'media-type="application/xhtml+xml"/>'
        )
        spine_items.append(f'    <itemref idref="chapter-{index:03d}"/>')

    return f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid" xml:lang="{_attr(book.language)}">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="bookid">{_escape(book.identifier)}</dc:identifier>
    <dc:title>{_escape(book.title)}</dc:title>{creator}{description}
    <dc:language>{_escape(book.language)}</dc:language>
    <meta property="dcterms:modified">{_escape(book.generated_at)}</meta>
    <meta name="generator" content="pdf2epub {__version__}"/>
  </metadata>
  <manifest>
{chr(10).join(manifest_items)}
  </manifest>
  <spine toc="ncx">
{chr(10).join(spine_items)}
  </spine>
  <guide>
    <reference type="toc" title="{_attr(_nav_title(book.language))}" href="nav.xhtml"/>
    <reference type="text" title="{_attr(book.chapters[0].title)}" href="chapter-001.xhtml"/>
  </guide>
</package>
"""


_CONTAINER_XML = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>
"""


def _styles(book: Book) -> str:
    css = _read_template("styles.css")
    if book.css_extra.strip():
        css = css.rstrip() + "\n\n/* User styles */\n" + book.css_extra.strip() + "\n"
    return css


def write_epub(book: Book, output_path: Path) -> Path:
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    if not book.chapters:
        raise ValueError("EPUB 至少需要一个章节。")

    fd, temp_name = tempfile.mkstemp(
        prefix=f".{output_path.stem}.",
        suffix=".epub.tmp",
        dir=str(output_path.parent),
    )
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        with zipfile.ZipFile(temp_path, "w") as archive:
            mimetype_info = zipfile.ZipInfo("mimetype")
            mimetype_info.compress_type = zipfile.ZIP_STORED
            archive.writestr(mimetype_info, b"application/epub+zip")

            files: list[tuple[str, str]] = [
                ("META-INF/container.xml", _CONTAINER_XML),
                ("OEBPS/content.opf", _opf_document(book)),
                ("OEBPS/nav.xhtml", _nav_document(book)),
                ("OEBPS/toc.ncx", _ncx_document(book)),
                ("OEBPS/styles.css", _styles(book)),
                ("OEBPS/titlepage.xhtml", _titlepage_document(book)),
            ]
            for index, chapter in enumerate(book.chapters, start=1):
                files.append(
                    (
                        f"OEBPS/chapter-{index:03d}.xhtml",
                        _chapter_document(book, chapter.title, chapter.blocks),
                    )
                )
            for name, content in files:
                archive.writestr(name, content.encode("utf-8"))
        try:
            os.chmod(temp_path, 0o644)
        except OSError:
            pass
        os.replace(temp_path, output_path)
    except Exception:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return output_path
