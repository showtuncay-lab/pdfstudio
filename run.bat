@echo off
REM PDF Studio baslatici (Windows). Ilk calistirmada sanal ortam kurar.
cd /d "%~dp0"
if not exist .venv (
    py -3 -m venv .venv
    call .venv\Scripts\activate.bat
    python -m pip install --upgrade pip
    pip install -e .
) else (
    call .venv\Scripts\activate.bat
)
python -m pdfstudio %*
