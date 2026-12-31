"""CLI for converting MinerU middle-json output to a fixed-template EPUB."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .epub import write_epub
from .mineru import build_book, build_report, load_middle_json


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pdf2epub-mineru",
        description=(
            "把 MinerU 生成的 middle_json 转换成 pdf2epub 固定模板的 EPUB。"
            "推荐先用 MinerU 的 basic/standard 档解析扫描版 PDF。"
        ),
    )
    parser.add_argument("middle_json", type=Path, help="MinerU middle_json.json")
    parser.add_argument("--pdf", type=Path, help="原 PDF，用于读取书签章节")
    parser.add_argument("-o", "--output", type=Path, required=True, help="输出 EPUB")
    parser.add_argument("--title", help="覆盖书名")
    parser.add_argument("--author", help="覆盖作者")
    parser.add_argument("--language", default="zh-CN", help="语言，默认 zh-CN")
    parser.add_argument("--report", type=Path, help="输出 JSON 结构报告")
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="覆盖已存在的输出文件",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    output = args.output.expanduser().resolve()
    if output.exists() and not args.overwrite:
        print(f"错误：输出文件已存在：{output}（使用 --overwrite 覆盖）", file=sys.stderr)
        return 2

    try:
        middle = load_middle_json(args.middle_json)
        book = build_book(
            middle,
            pdf_path=args.pdf,
            title=args.title,
            author=args.author,
            language=args.language,
        )
        write_epub(book, output)
        report = build_report(book)
        if args.report:
            report_path = args.report.expanduser().resolve()
            report_path.parent.mkdir(parents=True, exist_ok=True)
            report_path.write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    print(f"输出：{output}")
    print(f"章节：{len(book.chapters)}  |  字符：{book.char_count}")
    for chapter in book.chapters:
        print(f"  {chapter.title}  [第 {chapter.start_page + 1}-{chapter.end_page + 1} 页]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
