#!/usr/bin/env bash
# PDF Studio baslatici (Linux/macOS)
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
  . .venv/bin/activate
  pip install --upgrade pip
  pip install -e .
else
  . .venv/bin/activate
fi
python -m pdfstudio "$@"
