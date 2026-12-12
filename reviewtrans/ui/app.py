from __future__ import annotations

import sys

from PyQt6 import QtCore, QtGui, QtWidgets

from .. import APP_NAME
from ..core.config import SettingsStore
from ..core import piper
from ..core.paths import fonts_dir, register_dll_dirs, resource_path
from .main_window import MainWindow
from .jobs import run_background
from .state import AppState
from .theme import apply_theme


def load_user_fonts() -> None:
    folder = fonts_dir()
    for path in folder.iterdir():
        if path.suffix.lower() in (".ttf", ".otf", ".ttc"):
            QtGui.QFontDatabase.addApplicationFont(str(path))


def main() -> int:
    register_dll_dirs()
    QtWidgets.QApplication.setHighDpiScaleFactorRoundingPolicy(
        QtCore.Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QtWidgets.QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("ReviewTrans")
    icon_path = resource_path("icon.ico")
    if icon_path.exists():
        app.setWindowIcon(QtGui.QIcon(str(icon_path)))
    load_user_fonts()
    apply_theme(app)
    state = AppState(SettingsStore())
    window = MainWindow(state)
    window.show()
    profile = state.settings.find_tts(state.settings.default_tts_profile)
    if not profile or profile.kind != "piper_local":
        profile = next((p for p in state.settings.tts_profiles if p.kind == "piper_local"), None)
    voice = profile.option("voice", piper.DEFAULT_VOICE) if profile else piper.DEFAULT_VOICE
    warmup = run_background(lambda progress, stop: piper.worker.preload(voice, progress, stop),
                            on_done=lambda _result: window.pages["resources"].refresh_piper(),
                            on_error=lambda msg: window.statusBar().showMessage(f"Piper: {msg}"),
                            on_progress=lambda _pct, msg: window.statusBar().showMessage(msg))

    def shutdown():
        warmup.stop_event.set()
        window.pages["resources"].shutdown()
        piper.worker.shutdown()

    app.aboutToQuit.connect(shutdown)
    try:
        return app.exec()
    finally:
        shutdown()
        warmup.wait()
        for thread in window.pages["resources"].threads:
            thread.wait()
