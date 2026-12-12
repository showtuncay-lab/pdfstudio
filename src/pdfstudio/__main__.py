import multiprocessing
import sys


def main(argv=None):
    from PySide6.QtWidgets import QApplication

    from .ui.main_window import APP_NAME, MainWindow

    argv = list(sys.argv if argv is None else argv)
    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    win = MainWindow()
    win.show()
    files = [a for a in argv[1:] if not a.startswith("-")]
    if files:
        win.open_path(files[0])
    code = app.exec()
    win.client.shutdown()
    return code


if __name__ == "__main__":
    multiprocessing.freeze_support()     # PyInstaller / Windows icin
    sys.exit(main())
