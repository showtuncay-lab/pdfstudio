"""PyInstaller giris noktasi (paket icinde goreli import kullanan __main__ dogrudan calistirilamaz)."""
import multiprocessing

from pdfstudio.__main__ import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
