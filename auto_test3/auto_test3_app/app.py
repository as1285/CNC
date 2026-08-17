import sys

from PySide6.QtWidgets import QApplication

from .main_window import MainWindow



def run_app():
    app = QApplication(sys.argv)
    mainwindow = MainWindow()
    mainwindow.show()
    return app.exec()
