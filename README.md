# pdf2epub

`pdf2epub` 将 PDF 电子书转换成干净、可重排、以正文为中心的 EPUB，并统一章节模板、目录、脚注和文本清洗规则。

项目提供两条转换链路：

| 链路 | 适用场景 | 说明 |
| --- | --- | --- |
| MinerU + 固定模板 | 扫描版中文书、复杂版面 | MinerU 负责版面、段落和脚注识别；本项目负责章节、清洗、注释关联和 EPUB 生成 |
| 内置 PyMuPDF/Tesseract | 有文字层的 PDF、简单扫描件 | 依赖较少，适合快速转换和自定义清理 |

两条链路最终都生成 `Book` 模型，并通过同一套固定模板写出 EPUB 3。

## 主要功能

- 按 PDF 书签建立章节层级，保留分节标题和较小的粗体小标题。
- 删除封面、版权页、目录页、页眉、页码、广告和图片，只输出正文。
- 合并跨页段落，保留章内标题、列表和章末注释。
- 识别常见注释标记并统一为章内连续编号，支持正文与注释之间的双向跳转。
- 生成固定的标题页、目录、每章独立 XHTML、NCX 兼容层和统一样式。
- 输出 JSON 转换报告，便于检查章节、字符数、脚注和清理结果。

## 安装

需要 Python 3.10 或更高版本。

```bash
python3 -m pip install -e .
```

安装后会提供 `pdf2epub` 和 `pdf2epub-mineru` 两个命令。也可以直接使用 `bin/` 下的启动脚本。

### 可选：MinerU

MinerU 体积较大，建议安装在独立虚拟环境中：

```bash
python3 -m venv .mineru
. .mineru/bin/activate
python3 -m pip install -r requirements-mineru.txt
mineru-kit models download --tier basic --small-backend onnx
```

`basic` 档可只用 CPU 运行。模型、虚拟环境和缓存目录都已加入 `.gitignore`。

## 使用 MinerU 转换扫描书

先用 MinerU 解析 PDF：

```bash
mineru-kit parse input.pdf \
  -o input.middle.json \
  --format middle_json \
  --tier basic \
  --ocr-mode ocr
```

再生成 EPUB：

```bash
pdf2epub-mineru input.middle.json \
  --pdf input.pdf \
  -o input.epub \
  --title "书名" \
  --author "作者" \
  --report input.report.json
```

`--pdf` 用于读取原书签和元数据。没有书签时，转换器会退化为单个“正文”章节，识别出的标题只作为该章内部的标题保留。

## 使用内置链路

有文字层的 PDF 可以直接转换：

```bash
./bin/pdf2epub input.pdf -o input.epub --title "书名" --author "作者"
```

常用选项：

```bash
# 生成转换报告
./bin/pdf2epub input.pdf --report

# 只分析，不写 EPUB
./bin/pdf2epub input.pdf --dry-run --report report.json

# 扫描件 OCR
./bin/pdf2epub scan.pdf --ocr auto --ocr-lang chi_sim+eng

# 追加自定义样式
./bin/pdf2epub input.pdf --css custom.css
```

内置 OCR 需要 Tesseract 和对应语言包。例如 Ubuntu/Debian 可安装 `tesseract-ocr`、`tesseract-ocr-chi-sim` 和 `tesseract-ocr-eng`。`scripts/download_tessdata.sh` 可下载精度更高的可选模型。

运行 `pdf2epub --help` 或 `pdf2epub-mineru --help` 可查看全部参数。

## 注释处理

注释识别采用保守策略：

- MinerU 输出的页脚块是注释正文的来源。
- 支持常见阿拉伯数字和圆圈数字标记，例如 `1`、`①`、`⑴` 及扩展圈号。
- 只有页码和编号能够对应时才建立链接，并把正文标记改成章内连续编号。
- 章末注释去掉原始编号前缀，统一由模板编号。
- 一个页脚块里合并了多条注释时，会按连续的圈号和句界拆分。
- 无法可靠匹配的续注或 OCR 片段仍保留在章末，不会猜测其正文位置。

PDF 版式差异很大，因此新格式应附带最小复现样例和回归测试，而不是放宽全局匹配规则。

## 示例与测试

运行合成演示：

```bash
python3 -m pip install -e ".[test]"
make demo
```

`examples/make_demo.py` 会生成完全合成的中文演示 PDF，包含封面、版权页、目录、页眉、页码、双栏页和广告。生成文件不提交到仓库。演示脚本需要 Pillow 和系统中文 TrueType 字体；Ubuntu/Debian 可安装 `fonts-noto-cjk`。

运行测试：

```bash
make test
```

扫描页 OCR 集成测试默认跳过。安装 Tesseract 和中文语言包后运行：

```bash
make test-ocr
```

## 项目结构

```text
bin/                     源码树启动脚本
pdf2epub/                转换、清洗、章节、注释和 EPUB 实现
pdf2epub/templates/      固定 XHTML 与 CSS 模板
examples/make_demo.py    合成演示生成器
scripts/                 OCR 模型辅助脚本
tests/                   unittest 测试与回归用例
```

MinerU 链路中，`mineru.py` 把中间 JSON 转换为共享 `Book` 模型；`epub.py` 写出 EPUB 3。内置链路则由 `extract.py` 取字，经 `clean.py`、`structure.py` 进入同一个模型。

## 已知限制

- OCR 仍可能漏字、误识别形近字或漏掉脚注块，正式转换后应抽查。
- 复杂注释体系只能渐进支持；无法确定对应关系的标记会保留，不会强行链接。
- 当前输出以正文为主，图片、表格图片和公式图片不会写入 EPUB。
- EPUB 可重排，不保留原 PDF 的分页和固定版式。
- MinerU 链路没有 PDF 书签时，章节切分质量取决于 MinerU 的标题识别结果。

## 贡献与许可证

提交问题、测试和补丁前请阅读 [CONTRIBUTING.md](CONTRIBUTING.md)。请勿在问题或测试夹具中上传受版权保护的图书；使用合成文本或有权分发的最小样例。

本项目采用 [GNU Affero General Public License v3.0 only](LICENSE)（SPDX：`AGPL-3.0-only`）。分发修改版本或通过网络向用户提供修改版本时，请遵守 `LICENSE` 中的源码提供、许可证声明和网络交互条款。
