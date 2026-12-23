#!/bin/sh
set -eu

cd "$(dirname "$0")"
PYTHON="${PYTHON:-python3}"

"$PYTHON" -m pip install -r requirements.txt
"$PYTHON" -m pip install pyinstaller
"$PYTHON" -m PyInstaller \
  --clean \
  --noconfirm \
  --onedir \
  --name QAJobScout \
  --distpath dist \
  --workpath build \
  dou_scout.py

APP_DIR="dist/QAJobScout"
if [ ! -f "$APP_DIR/filters.yaml" ]; then
  cp filters.yaml "$APP_DIR/filters.yaml"
fi
if [ ! -f "$APP_DIR/.env.example" ]; then
  cp .env.example "$APP_DIR/.env.example"
fi
if [ ! -f "$APP_DIR/.env" ]; then
  cp .env.example "$APP_DIR/.env"
fi

printf 'Standalone executable: %s/QAJobScout\n' "$APP_DIR"