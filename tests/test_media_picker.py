from pathlib import Path

from PyQt6 import QtCore, QtGui, QtWidgets

from reviewtrans.core.config import SettingsStore, builtin_presets
from reviewtrans.core.models import BatchSettings, LAYER_IMAGE
from reviewtrans.ui.pages.tools import ToolsPage
from reviewtrans.ui.state import AppState
from reviewtrans.ui.widgets.batch_settings import BatchSettingsDialog


def check_picker(dialog, mode):
    assert dialog.isVisible()
    assert dialog.fileMode() == mode
    assert dialog.testOption(QtWidgets.QFileDialog.Option.DontUseNativeDialog)
    assert dialog.testOption(QtWidgets.QFileDialog.Option.DontUseCustomDirectoryIcons)


def test_batch_image_picker(qapp, home, tmp_path):
    batch = BatchSettingsDialog(BatchSettings(apply_layers=True), builtin_presets())
    panel = batch.layer_panel
    panel.add_bottom_blur()
    panel.add_layer(LAYER_IMAGE)
    picker = panel._image_picker
    check_picker(picker, QtWidgets.QFileDialog.FileMode.ExistingFile)
    panel.add_layer(LAYER_IMAGE)
    assert panel._image_picker is picker
    picker.reject()
    assert panel._image_picker is None and len(panel.doc.layers) == 1

    logo = tmp_path / "ảnh logo.png"
    image = QtGui.QImage(8, 8, QtGui.QImage.Format.Format_RGB32)
    image.fill(QtCore.Qt.GlobalColor.blue)
    assert image.save(str(logo))
    panel.add_layer(LAYER_IMAGE)
    picker = panel._image_picker
    picker.setDirectory(str(tmp_path))
    picker.selectFile(logo.name)
    QtCore.QMetaObject.invokeMethod(picker, "accept")
    assert panel._image_picker is None and len(panel.doc.layers) == 2
    assert Path(panel.doc.layers[-1].image_path) == logo
    panel.image_path._browse()
    check_picker(panel.image_path._image_picker, QtWidgets.QFileDialog.FileMode.ExistingFile)
    panel.image_path._image_picker.reject()
    assert Path(panel.doc.layers[-1].image_path) == logo
    batch.close()


def test_merge_picker(qapp, home, tmp_path):
    page = ToolsPage(AppState(SettingsStore()))
    try:
        page.add()
        picker = page._video_picker
        check_picker(picker, QtWidgets.QFileDialog.FileMode.ExistingFiles)
        page.add()
        assert page._video_picker is picker
        picker.reject()
        assert page._video_picker is None and not page.paths()
        page.add()
        paths = [str(tmp_path / f"ep{i}.mp4") for i in range(96)]
        page._video_picker.filesSelected.emit(paths)
        assert page.paths() == paths
        page._video_picker.reject()
    finally:
        page.shutdown()
        page.close()
