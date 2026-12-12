# PyInstaller tanimi: tek klasorlu (onedir) uygulama.  Kullanim:  pyinstaller packaging/pdfstudio.spec --noconfirm
# Not: multiprocessing "spawn" kullanildigi icin __main__ freeze_support() cagiriyor (hazir).
from PyInstaller.utils.hooks import collect_submodules

block_cipher = None
hidden = collect_submodules("pdfstudio") + ["pdf2docx", "openpyxl", "docx"]

a = Analysis(
    ["launch.py"],
    pathex=["../src"],
    datas=[("../src/pdfstudio/assets/fonts/*", "pdfstudio/assets/fonts")],
    hiddenimports=hidden,
    excludes=["tkinter", "pkg_resources", "setuptools", "PySide6.QtWebEngineCore", "PySide6.QtQml", "PySide6.Qt3DCore"],
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="PDFStudio", console=False, icon=None)
coll = COLLECT(exe, a.binaries, a.zipfiles, a.datas, name="PDFStudio")
