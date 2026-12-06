"""Entry point for the NewAI.exe and NewAI.app desktop packages."""
import os
import sys

from PySide6.QtWidgets import QApplication, QMessageBox


def external_tools_environment():
    if not getattr(sys, 'frozen', False):
        return
    if sys.platform == 'win32':
        from ctypes import windll

        windll.kernel32.SetDllDirectoryW(None)  # External Python and Node use their own libraries.
    elif sys.platform.startswith('linux'):
        original = os.environ.pop('LD_LIBRARY_PATH_ORIG', None)
        if original is None:
            os.environ.pop('LD_LIBRARY_PATH', None)
        else:
            os.environ['LD_LIBRARY_PATH'] = original


def main():
    app = QApplication(sys.argv)
    app.setApplicationName('NewAI')
    app.setOrganizationName('NewLandTV')
    smoke = '--smoke' in sys.argv
    try:
        from ua_studio import VERSION, create_panel, smoke_window
        from ua_setup import available_node, available_python

        app.setApplicationVersion(VERSION)
        window = create_panel()
        external_tools_environment()
        app.setWindowIcon(window.windowIcon())
        window.resize(860, 820)
        window.show()
        if smoke and '--smoke-tools' in sys.argv:
            available_python()
            available_node()
        return smoke_window(app, window) if smoke else app.exec()
    except (OSError, RuntimeError, ValueError):
        if not smoke:
            QMessageBox.critical(None, 'NewAI를 열지 못했어요',
                                 '이 버전의 실행 파일을 준비하지 못했어요. 설치 파일과 사용자 폴더의 쓰기 권한을 확인해 주세요.')
        else:
            raise
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
