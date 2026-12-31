"""Command-line interface for pdf2epub."""

from __future__ import annotations

import argparse
import re
import sys
import traceback
from pathlib import Path

from . import __version__
from .convert import (
    ConversionOptions,
    OutputExistsError,
    convert_pdf,
    format_summary,
    write_report,
)
from .extract import Pdf2EpubError


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pdf2epub",
        description=(
            "把 PDF 电子书转换成干净的纯文字 EPUB。默认丢弃封面、版权页、"
            "目录页、页眉、页码、出版社信息、二维码和图片，只保留正文。"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""示例：
  pdf2epub 我的书.pdf
  pdf2epub 我的书.pdf -o 我的书_文字版.epub --title "我的书" --author "某某"
  pdf2epub 扫描版.pdf --ocr always --ocr-lang chi_sim+eng
  pdf2epub 书.pdf --dry-run --report 检查报告.json
""",
    )
    parser.add_argument("input", type=Path, help="输入 PDF 文件")
    parser.add_argument("-o", "--output", type=Path, help="输出 EPUB 路径（默认同名 .epub）")
    parser.add_argument("--title", help="覆盖书名")
    parser.add_argument("--author", help="覆盖作者；传空字符串可清除元数据作者")
    parser.add_argument("--language", help="覆盖语言，如 zh-CN、en、ja")
    parser.add_argument("--identifier", help="覆盖 EPUB 唯一标识符")
    parser.add_argument(
        "--ocr",
        choices=("auto", "always", "never"),
        default="auto",
        help="OCR 策略：auto 只识别扫描页（默认），always 全部重识别，never 关闭",
    )
    parser.add_argument(
        "--ocr-lang",
        default="chi_sim+eng",
        help="Tesseract 语言包，默认 chi_sim+eng",
    )
    parser.add_argument(
        "--ocr-dpi",
        type=int,
        default=300,
        help="OCR 渲染分辨率，默认 300",
    )
    parser.add_argument(
        "--ocr-psm",
        type=int,
        choices=(1, 3, 4, 6, 11),
        default=4,
        help="Tesseract 版面模式，默认 4（单栏）；双栏扫描件可试 3",
    )
    parser.add_argument(
        "--tessdata-dir",
        type=Path,
        help="自定义 Tesseract 语言模型目录（例如 tessdata_best）",
    )
    parser.add_argument(
        "--keep-publication-info",
        action="store_true",
        help="保留标题页、版权页和出版信息（目录页仍会移除以避免重复）",
    )
    parser.add_argument(
        "--css",
        type=Path,
        help="追加自定义 CSS 文件（只覆盖样式，不改变固定模板结构）",
    )
    parser.add_argument(
        "--report",
        nargs="?",
        const="",
        metavar="FILE",
        help="写出 JSON 转换报告；省略文件名时写到输出文件旁",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只分析并清理，不写入 EPUB",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="覆盖已存在的输出文件",
    )
    parser.add_argument("--password", help="加密 PDF 的密码")
    parser.add_argument("--verbose", action="store_true", help="显示章节与逐页清理详情")
    parser.add_argument("-q", "--quiet", action="store_true", help="不显示转换摘要")
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


def _validate_language(language: str | None) -> str | None:
    if language is None:
        return None
    language = language.strip()
    if not re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*", language):
        raise ValueError(f"语言标签不合法：{language!r}（示例：zh-CN、en、ja）")
    return language


def _verbose_details(result) -> str:
    lines = ["", "章节："]
    for index, chapter in enumerate(result.book.chapters, start=1):
        lines.append(
            f"  {index:02d}. {chapter.title}  "
            f"[第 {chapter.start_page + 1}-{chapter.end_page + 1} 页, "
            f"{chapter.char_count} 字符, {chapter.source}]"
        )
    lines.append("")
    lines.append("逐页：")
    for page in result.document.pages:
        drops = ", ".join(
            f"{reason}={count}" for reason, count in sorted(page.dropped_counts.items())
        )
        drop_text = f"  移除: {drops}" if drops else ""
        lines.append(
            f"  p{page.number:03d}  {page.page_class:<11} "
            f"{page.char_count:>6} 字符{drop_text}"
        )
    if result.document.warnings:
        lines.append("")
        lines.append("警告：")
        lines.extend(f"  - {warning}" for warning in result.document.warnings)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    input_path = args.input.expanduser().resolve()
    output_path = args.output.expanduser().resolve() if args.output else input_path.with_suffix(".epub")
    if output_path.suffix.lower() != ".epub":
        print("警告：输出文件扩展名不是 .epub。", file=sys.stderr)

    try:
        language = _validate_language(args.language)
        if args.ocr_dpi < 100 or args.ocr_dpi > 600:
            raise ValueError("--ocr-dpi 必须在 100 到 600 之间。")
        css_extra = ""
        if args.css:
            css_path = args.css.expanduser().resolve()
            css_extra = css_path.read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2

    report_path: Path | None = None
    if args.report is not None:
        if args.report:
            report_path = Path(args.report).expanduser().resolve()
        else:
            base = output_path if not args.dry_run else input_path.with_suffix("")
            report_path = base.with_suffix(".report.json") if base.suffix else Path(str(base) + ".report.json")

    progress = None
    if not args.quiet:
        last_reported = 0

        def progress(done: int, total: int) -> None:
            nonlocal last_reported
            if done == total or done - last_reported >= 5:
                print(
                    f"\r读取/OCR：{done}/{total} 页",
                    end="" if done < total else "\n",
                    file=sys.stderr,
                    flush=True,
                )
                last_reported = done

    options = ConversionOptions(
        title=args.title,
        author=args.author,
        language=language,
        identifier=args.identifier,
        password=args.password,
        ocr_mode=args.ocr,
        ocr_language=args.ocr_lang,
        ocr_dpi=args.ocr_dpi,
        ocr_psm=args.ocr_psm,
        ocr_tessdata_dir=(
            str(args.tessdata_dir.expanduser().resolve())
            if args.tessdata_dir
            else None
        ),
        keep_publication_info=args.keep_publication_info,
        css_extra=css_extra,
        overwrite=args.overwrite,
        dry_run=args.dry_run,
        progress=progress,
    )

    if not args.quiet:
        print(f"正在转换：{input_path.name}", file=sys.stderr)

    try:
        result = convert_pdf(input_path, output_path, options=options)
        if report_path:
            write_report(result.report, report_path)
        if not args.quiet:
            print("", file=sys.stderr)
            print(format_summary(result), file=sys.stderr)
            if args.dry_run:
                print("试运行：未写入 EPUB。", file=sys.stderr)
            if report_path:
                print(f"报告：{report_path}", file=sys.stderr)
            if args.verbose:
                print(_verbose_details(result), file=sys.stderr)
        return 0
    except OutputExistsError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except Pdf2EpubError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        if args.verbose:
            traceback.print_exc()
        return 2
    except KeyboardInterrupt:
        print("\n已取消。", file=sys.stderr)
        return 130
    except Exception as exc:  # pragma: no cover - defensive CLI boundary
        print(f"未预期的错误：{exc}", file=sys.stderr)
        if args.verbose:
            traceback.print_exc()
        else:
            print("可加 --verbose 查看完整堆栈。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
