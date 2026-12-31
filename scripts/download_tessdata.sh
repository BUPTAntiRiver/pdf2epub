#!/usr/bin/env bash
# Download the higher-accuracy Tesseract "best" models for Chinese OCR.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST="${1:-$ROOT/tessdata_best}"
BASE="https://github.com/tesseract-ocr/tessdata_best/raw/main"

mkdir -p "$DEST"
for language in chi_sim chi_sim_vert eng; do
  target="$DEST/$language.traineddata"
  if [[ -s "$target" ]]; then
    echo "已存在：$target"
    continue
  fi
  echo "下载 $language ..."
  curl -L --fail --progress-bar -o "$target" "$BASE/$language.traineddata"
done

echo "完成：$DEST"
echo "使用：./bin/pdf2epub 扫描书.pdf --ocr auto --tessdata-dir \"$DEST\""
