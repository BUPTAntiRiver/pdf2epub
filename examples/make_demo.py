#!/usr/bin/env python3
"""Generate examples/demo.pdf, a deliberately noisy sample book.

The sample contains a picture cover, title page, CIP/copyright page, table of
contents, running headers, page numbers, a two-column page, an advertisement and
a back copyright page.  It is used by the test suite and by the README demo.
"""

from __future__ import annotations

import random
import tempfile
from pathlib import Path

import fitz
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "examples" / "demo.pdf"

PAGE_WIDTH = 420
PAGE_HEIGHT = 595
FONT_CANDIDATES = [
    Path("/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf"),
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc"),
    Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
]


def find_font() -> Path:
    for candidate in FONT_CANDIDATES:
        if candidate.is_file():
            return candidate
    raise SystemExit("找不到中文字体，无法生成演示 PDF。")


FONT = find_font()


def new_page(doc: fitz.Document) -> fitz.Page:
    page = doc.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
    return page


def add_text(
    page: fitz.Page,
    rect: fitz.Rect,
    text: str,
    *,
    size: float = 10.5,
    align: int = 0,
    lineheight: float = 1.55,
) -> None:
    spare = page.insert_textbox(
        rect,
        text,
        fontsize=size,
        fontname="china-s",
        lineheight=lineheight,
        align=align,
    )
    if spare < -2:
        raise RuntimeError(f"文字溢出页面：{text[:30]!r}")


def add_heading(page: fitz.Page, lines: list[str], *, size: float = 24) -> None:
    height = size * 1.35 * len(lines) + 14
    add_text(
        page,
        fitz.Rect(40, 74, PAGE_WIDTH - 40, 74 + height),
        "\n".join(lines),
        size=size,
        align=1,
        lineheight=1.35,
    )


def add_running_header(page: fitz.Page, chapter: str, page_number: int) -> None:
    add_text(page, fitz.Rect(40, 14, 220, 38), "文字的力量", size=8, lineheight=1.0)
    add_text(
        page,
        fitz.Rect(200, 14, PAGE_WIDTH - 40, 38),
        chapter,
        size=8,
        align=2,
        lineheight=1.0,
    )
    add_text(
        page,
        fitz.Rect(180, 560, 240, 586),
        str(page_number),
        size=8,
        align=1,
        lineheight=1.0,
    )


def add_body(page: fitz.Page, paragraphs: list[str], *, top: float = 132) -> None:
    add_text(
        page,
        fitz.Rect(40, top, PAGE_WIDTH - 40, 548),
        "\n\n".join(paragraphs),
        size=10.5,
        lineheight=1.6,
    )


def make_cover_image(path: Path) -> None:
    image = Image.new("RGB", (PAGE_WIDTH, PAGE_HEIGHT), "#16324f")
    draw = ImageDraw.Draw(image)
    title_font = ImageFont.truetype(str(FONT), 44)
    small_font = ImageFont.truetype(str(FONT), 18)
    tiny_font = ImageFont.truetype(str(FONT), 14)
    draw.rectangle((32, 32, PAGE_WIDTH - 32, PAGE_HEIGHT - 32), outline="#d7c7a1", width=2)
    draw.text((PAGE_WIDTH / 2, 150), "文字的力量", font=title_font, fill="#f6f1e7", anchor="mm")
    draw.text((PAGE_WIDTH / 2, 208), "一个关于阅读与写作的故事", font=small_font, fill="#d7c7a1", anchor="mm")
    draw.line((120, 238, PAGE_WIDTH - 120, 238), fill="#d7c7a1", width=1)
    draw.text((PAGE_WIDTH / 2, 420), "林 川", font=small_font, fill="#f6f1e7", anchor="mm")
    draw.text((PAGE_WIDTH / 2, 520), "某某出版社", font=tiny_font, fill="#d7c7a1", anchor="mm")
    image.save(path, "JPEG", quality=90)


def make_barcode_image(path: Path) -> None:
    image = Image.new("RGB", (220, 80), "white")
    draw = ImageDraw.Draw(image)
    rng = random.Random(42)
    x = 8
    while x < 212:
        width = rng.choice((1, 1, 2, 2, 3))
        if rng.random() > 0.42:
            draw.rectangle((x, 6, x + width - 1, 64), fill="black")
        x += width + rng.choice((1, 2))
    draw.text((110, 71), "978-7-123-45678-9", font=ImageFont.truetype(str(FONT), 9), fill="black", anchor="mm")
    image.save(path, "PNG")


def make_qr_image(path: Path) -> None:
    image = Image.new("RGB", (150, 150), "white")
    draw = ImageDraw.Draw(image)
    rng = random.Random(7)
    cell = 10
    for row in range(13):
        for column in range(13):
            if rng.random() > 0.55:
                draw.rectangle(
                    (10 + column * cell, 10 + row * cell, 10 + column * cell + cell - 2, 10 + row * cell + cell - 2),
                    fill="black",
                )
    for x, y in ((10, 10), (90, 10), (10, 90)):
        draw.rectangle((x, y, x + 34, y + 34), outline="black", width=4)
    image.save(path, "PNG")


def build_pdf(output: Path) -> None:
    doc = fitz.open()
    with tempfile.TemporaryDirectory(prefix="pdf2epub-demo-") as temp_dir:
        temp = Path(temp_dir)
        cover_path = temp / "cover.jpg"
        barcode_path = temp / "barcode.png"
        qr_path = temp / "qr.png"
        make_cover_image(cover_path)
        make_barcode_image(barcode_path)
        make_qr_image(qr_path)

        # 1. Picture cover: should be discarded entirely.
        cover = new_page(doc)
        cover.insert_image(fitz.Rect(0, 0, PAGE_WIDTH, PAGE_HEIGHT), filename=str(cover_path))

        # 2. Title page.
        page = new_page(doc)
        add_text(page, fitz.Rect(40, 170, 380, 240), "文字的力量", size=32, align=1, lineheight=1.3)
        add_text(page, fitz.Rect(40, 248, 380, 280), "一个关于阅读与写作的故事", size=13, align=1)
        add_text(page, fitz.Rect(40, 360, 380, 390), "林 川", size=15, align=1)
        add_text(page, fitz.Rect(40, 500, 380, 528), "某某出版社", size=11, align=1)
        add_text(page, fitz.Rect(40, 530, 380, 552), "2026 年 1 月", size=10, align=1)

        # 3. CIP / copyright page.
        page = new_page(doc)
        lines = [
            "图书在版编目（CIP）数据",
            "文字的力量 / 林川著. — 北京：某某出版社，2026.1",
            "ISBN 978-7-123-45678-9",
            "Ⅰ. 文… Ⅱ. 林… Ⅲ. 长篇小说-中国-当代 Ⅳ. I247.5",
            "中国国家版本馆CIP数据核字（2026）第001号",
            "",
            "责任编辑：张三",
            "封面设计：李四",
            "出版发行：某某出版社",
            "地址：北京市某某区某某路 1 号",
            "邮编：100000",
            "电话：010-12345678",
            "网址：www.example.com",
            "开本：880×1230 1/32",
            "印张：8.5",
            "字数：180 千字",
            "版次：2026 年 1 月第 1 版",
            "印次：2026 年 1 月第 1 次印刷",
            "书号：ISBN 978-7-123-45678-9",
            "定价：49.80 元",
            "版权所有 侵权必究",
        ]
        y = 54
        for line in lines:
            if line:
                add_text(page, fitz.Rect(40, y, 380, y + 18), line, size=8.5, lineheight=1.0)
            y += 18
        page.insert_image(fitz.Rect(120, 460, 300, 535), filename=str(barcode_path))

        # 4. Table of contents with dot leaders.
        page = new_page(doc)
        add_text(page, fitz.Rect(40, 60, 380, 116), "目录", size=24, align=1)
        toc = [
            ("前言", 5),
            ("第一章 起点", 6),
            ("第二章 分岔", 8),
            ("第三章 回声", 10),
            ("后记", 12),
            ("附录 一页资料", 13),
        ]
        y = 140
        for title, number in toc:
            text = f"{title} {'.' * (22 - len(title))} {number}"
            add_text(page, fitz.Rect(50, y, 370, y + 22), text, size=10.5, lineheight=1.0)
            y += 34

        # 5. Preface.
        page = new_page(doc)
        add_heading(page, ["前言"], size=24)
        add_body(
            page,
            [
                "这本书想讨论一个简单的问题：当文字离开纸张，它还剩什么？",
                "我们习惯了纸张的重量、油墨的气味和翻页的声音。可真正留下来的，往往只是句子本身。一句准确的话，可以在没有封面、没有插图、没有版权页的地方继续活着。",
                "所以，这是一次关于“减法”的尝试。删去装饰，留下可以被眼睛和耳朵接住的部分。",
            ],
            top=140,
        )

        # 6. Chapter one, page one.
        page = new_page(doc)
        add_running_header(page, "第一章 起点", 6)
        add_heading(page, ["第一章", "起点"], size=24)
        add_body(
            page,
            [
                "雨下了一整夜。林川站在窗前，看见城市的灯光被雨水拉成长长的线。",
                "他想起许多年前的那个下午，父亲把一本旧书放在桌上，说：读下去，你会明白。那时他并不明白。书页发黄，边角卷起，像一条被反复走过的路。",
                "后来他离开了那座小城。火车穿过平原时，他把那本书放在膝盖上，读到一句话：所有的出发，都是从一个句子开始的。",
            ],
            top=150,
        )

        # 7. Chapter one, page two.
        page = new_page(doc)
        add_running_header(page, "第一章 起点", 7)
        add_body(
            page,
            [
                "城市的生活并不像书里写的那样。白天，他在一间狭小的办公室里校对稿件；晚上，他回到出租屋，继续读那本旧书。",
                "有一次，他在稿件的空白处写下：这句话可以再短一点。编辑看见了，笑着说，你适合做这一行。",
                "他从此开始相信，删掉一个多余的词，和写下一个准确的词，同样重要。",
            ],
        )

        # 8. Chapter two, page one.
        page = new_page(doc)
        add_running_header(page, "第二章 分岔", 8)
        add_heading(page, ["第二章", "分岔"], size=24)
        add_body(
            page,
            [
                "二十六岁那年，林川辞去了出版社的工作。同事们不理解：一份稳定的工作，一间有窗的办公室，为什么不要？",
                "他没有解释。他只是想去看看，那些被印在纸上的故事，究竟是怎样从一个人的心里长出来的。",
                "临走的那个下午，老编辑把那本旧书还给他，说：书会替你记住一些事。",
            ],
            top=150,
        )

        # 9. Two-column page: reading order must be left column then right column.
        page = new_page(doc)
        add_running_header(page, "第二章 分岔", 9)
        left_text = (
            "左栏第一段。离开出版社以后，他去了很多地方。每到一座城市，"
            "他先去旧书店，再去车站。旧书店里有别人留下的批注，车站里有还没写完的告别。"
            "\n\n左栏第二段。他发现，同一本书在不同的人手里，会长出不同的意思。"
            "有人在页边画线，有人在空白处写字，也有人什么也不做，只是把书合上。"
            "\n\n左栏结束标记。"
        )
        right_text = (
            "右栏第一段。那年冬天，他在南方的一座小城停留了三个月。"
            "房东是一位退休教师，家里有一整面墙的书。她每天下午泡一壶茶，坐在窗边读一页。"
            "\n\n右栏第二段。她告诉他：读书不是为了记住，而是为了在某个时刻，"
            "突然听懂一句很久以前听过的话。"
            "\n\n右栏结束标记。"
        )
        add_text(page, fitz.Rect(38, 96, 204, 548), left_text, size=9.2, lineheight=1.55)
        add_text(page, fitz.Rect(216, 96, 382, 548), right_text, size=9.2, lineheight=1.55)

        # 10. Chapter three, page one.
        page = new_page(doc)
        add_running_header(page, "第三章 回声", 10)
        add_heading(page, ["第三章", "回声"], size=24)
        add_body(
            page,
            [
                "三个月后，他回到了北京。出版社的旧楼已经拆了，门口那棵槐树还在。",
                "老编辑退休了，在郊区种菜。他们偶尔通电话，说的都是些小事：今年的雨，新来的实习生，一本卖得不好的书。",
                "林川开始写自己的第一本书。他写得很慢，每写完一段，就删掉一些。",
            ],
            top=150,
        )

        # 11. Chapter three, page two.
        page = new_page(doc)
        add_running_header(page, "第三章 回声", 11)
        add_body(
            page,
            [
                "书出版的那天，他没有去发布会。他坐在家里，把样书从头到尾读了一遍，然后在扉页上写下：献给父亲。",
                "“文字不是声音的影子，”她写道，“它是另一种光。”",
                "他把这句话抄在笔记本上。窗外的雨停了，城市重新变得清晰。",
            ],
        )

        # 12. Afterword.
        page = new_page(doc)
        add_running_header(page, "后记", 12)
        add_heading(page, ["后记"], size=24)
        add_body(
            page,
            [
                "这个故事写完后，我把它放了一个月。再读时，发现很多句子仍然太重，于是又删了一些。",
                "留下来的文字不一定更好，但它们更接近我想说的东西。如果读者能从中听见一点回声，这本书就没有白写。",
            ],
            top=150,
        )

        # 13. Appendix.
        page = new_page(doc)
        add_running_header(page, "附录 一页资料", 13)
        add_heading(page, ["附录 一页资料"], size=20)
        add_body(
            page,
            [
                "一、本书中提到的旧书，出版于一九八七年，印数三千册。",
                "二、书中的城市没有具体名字，它由许多座城市拼接而成。",
                "三、作者写作时使用的参考书，大多来自二手书店。",
            ],
            top=130,
        )

        # 14. Advertisement page: should be stripped.
        page = new_page(doc)
        add_text(page, fitz.Rect(40, 50, 380, 90), "更多好书", size=22, align=1)
        add_text(page, fitz.Rect(40, 100, 380, 150), "扫码关注公众号，获取新书书单", size=11, align=1)
        page.insert_image(fitz.Rect(145, 170, 275, 300), filename=str(qr_path))
        add_text(page, fitz.Rect(40, 330, 380, 380), "限时优惠 6.8 折，全场包邮", size=12, align=1)
        add_text(page, fitz.Rect(40, 390, 380, 430), "定价：49.80 元", size=11, align=1)

        # 15. Back copyright page: should be stripped.
        page = new_page(doc)
        back_lines = [
            "文字的力量",
            "作者：林川",
            "出版发行：某某出版社",
            "地址：北京市某某区某某路 1 号",
            "邮编：100000",
            "电话：010-12345678",
            "网址：www.example.com",
            "印刷：某某印务有限公司",
            "开本：880×1230 1/32  印张：8.5  字数：180 千字",
            "版次：2026 年 1 月第 1 版  印次：2026 年 1 月第 1 次印刷",
            "书号：ISBN 978-7-123-45678-9",
            "定价：49.80 元",
            "版权所有 侵权必究",
        ]
        y = 80
        for line in back_lines:
            add_text(page, fitz.Rect(60, y, 360, y + 20), line, size=9, align=1, lineheight=1.0)
            y += 28

        doc.set_metadata(
            {
                "title": "文字的力量",
                "author": "林川",
                "subject": "纯文字排版演示",
                "creator": "pdf2epub demo generator",
                "producer": "PyMuPDF",
            }
        )
        doc.set_toc(
            [
                [1, "前言", 5],
                [1, "第一章 起点", 6],
                [1, "第二章 分岔", 8],
                [1, "第三章 回声", 10],
                [1, "后记", 12],
                [1, "附录 一页资料", 13],
            ]
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        doc.save(output, garbage=4, deflate=True)
        doc.close()


if __name__ == "__main__":
    build_pdf(OUTPUT)
    print(f"已生成：{OUTPUT}")
