from pathlib import Path

import pytest
from PyQt6 import QtGui, QtWidgets

from reviewtrans.core.batch_presets import BatchPresets
from reviewtrans.core.config import SettingsStore, builtin_presets
from reviewtrans.core.models import BatchSettings, Layer, SubtitleStyle
from reviewtrans.core.proc import MediaInfo
from reviewtrans.ui.pages.projects import VideosTab
from reviewtrans.ui.state import AppState
from reviewtrans.ui.widgets import batch_presets as controls
from reviewtrans.ui.widgets.batch_settings import BatchSettingsDialog


def sample(path):
    image = QtGui.QImage(32, 32, QtGui.QImage.Format.Format_ARGB32)
    image.fill(QtGui.QColor("red"))
    assert image.save(str(path))
    return BatchSettings(
        original_mode="duck", original_volume=13, preview_aspect="9:16",
        style=SubtitleStyle(position="top", font_size=46, bg_enabled=True, bg_opacity=25),
        apply_layers=True, layers=[
            Layer(type="image", name="Logo", image_path=str(path), opacity=0.42, x=-0.0125),
            Layer(type="text", text="Phim", start=5, end=15),
            Layer(type="blur", blur_mode="pixelate", enabled=False),
        ],
    )


def test_presets_assets_survive_update_and_delete(home, tmp_path):
    logo = tmp_path / "ảnh.png"
    original = sample(logo)
    lib = BatchPresets()
    saved = lib.save(original, " Dọc ")
    key = saved.preset_id
    lib.set_default(key)
    cached = Path(saved.layers[0].image_path)
    assert cached.parent == lib.assets and cached.read_bytes() == logo.read_bytes()
    assert str(logo) == original.layers[0].image_path
    logo.unlink()
    assert BatchPresets().default() == saved
    duplicate = lib.save(saved, "Bản sao")
    assert duplicate.preset_id != key and len(list(lib.assets.iterdir())) == 1
    lib.rename(key, "Phim dọc")
    assert BatchPresets().default().preset_name == "Phim dọc"
    with pytest.raises(ValueError):
        lib.rename(key, "bản SAO")
    with pytest.raises(ValueError):
        lib.save(original, "Logo thiếu")
    with pytest.raises(ValueError):
        lib.save(saved, "  ")
    assert len(BatchPresets().items) == 2
    image = QtGui.QImage(str(cached))
    image.fill(QtGui.QColor("blue"))
    assert image.save(str(logo))
    updated = lib.save(original, "Phim dọc", key)
    assert updated.layers[0].image_path != str(cached)
    assert QtGui.QImage(str(cached)).pixelColor(0, 0).name() == "#ff0000"
    lib.delete(key)
    assert BatchPresets().default() is None
    assert BatchPresets().get(duplicate.preset_id) == duplicate and cached.exists()


def test_first_enable_uses_independent_default_and_warns(qapp, home, tmp_path):
    lib = BatchPresets()
    preset = lib.save(sample(tmp_path / "ảnh.png"), "Phim dọc")
    lib.set_default(preset.preset_id)
    state = AppState(SettingsStore())
    tab = VideosTab(state)
    state.create_project(tmp_path, "S03")
    root = state.store.root
    for i, (w, h) in enumerate([(1920, 1080), (1080, 1920), (0, 0)]):
        state.store.add_video(state.project, str(tmp_path / f"{i}.mp4"), MediaInfo(width=w, height=h))
    state.save_project()
    assert state.project.batch_settings is None and not tab.batch_enabled.isChecked()
    tab.batch_enabled.click()
    assert state.project.batch_settings == preset
    assert "Phim dọc" in tab.batch_summary.text() and "2 layer" in tab.batch_summary.text()
    assert not tab.batch_warning.isHidden() and "1 video" in tab.batch_warning.text()
    state.project.batch_settings.original_volume = 55
    state.project.batch_settings.layers[1].text = "Riêng"
    tab.batch_enabled.click()
    assert tab.batch_warning.isHidden()
    state.create_project(tmp_path, "S04")
    tab.batch_enabled.click()
    assert state.project.batch_settings == preset
    assert tab.batch_warning.isHidden()
    lib.delete(preset.preset_id)
    state.open_project(root)
    assert not tab.batch_enabled.isChecked()
    tab.batch_enabled.click()
    assert state.project.batch_settings.original_volume == 55
    assert state.project.batch_settings.layers[1].text == "Riêng"
    state.create_project(tmp_path, "S05")
    state.project.template.audio.original_volume = 38
    tab.batch_enabled.click()
    assert state.project.batch_settings.original_volume == 38
    tab.close()


def test_dialog_preset_actions(qapp, home, tmp_path, monkeypatch):
    names = iter(["Kênh A", "Kênh B", "Kênh C"])
    monkeypatch.setattr(QtWidgets.QInputDialog, "getText", lambda *a, **kw: (next(names), True))
    monkeypatch.setattr(controls, "confirm", lambda *a: True)
    original = sample(tmp_path / "ảnh.png")
    dialog = BatchSettingsDialog(original, builtin_presets(), ratios=[16/9])
    bar = dialog.preset_bar
    assert not bar.default_check.isEnabled()
    bar.create_button.click()
    key = bar.active
    bar.default_check.click()
    assert BatchPresets().default() == dialog.settings()
    assert Path(dialog.settings().layers[0].image_path).parent == bar.library.assets
    bar._rename()
    bar._duplicate()
    assert len(BatchPresets().items) == 2
    assert dialog.settings().preset_name == "Kênh B"
    dialog.original_volume.setValue(67)
    dialog.hide_subtitles.setChecked(True)
    dialog.preview_aspect.set_value("16:9")
    dialog.layer_panel.add_bottom_blur()
    assert dialog.aspect_note.isHidden() and len(dialog.settings().layers) == 4
    assert BatchPresets().default().original_volume == 13
    bar.update_button.click()
    assert BatchPresets().default() == dialog.settings()
    bar.combo.setCurrentIndex(2)
    assert not bar.default_check.isChecked()
    assert not dialog.aspect_note.isHidden()
    assert dialog.preview_aspect.value() == "9:16"
    assert dialog._layer_doc.width == 1080 and dialog.layer_panel.list.count() == 3
    assert dialog.position.value() == "top" and dialog.original_volume.value() == 13
    assert not dialog.hide_subtitles.isChecked()
    assert dialog.settings().layers[0].x == -0.0125
    dialog.original_volume.setValue(54)
    monkeypatch.setattr(controls, "confirm", lambda *a: False)
    bar.combo.set_value(key)
    assert bar.combo.currentIndex() == 2 and dialog.original_volume.value() == 54
    monkeypatch.setattr(controls, "confirm", lambda *a: True)
    bar.combo.set_value(key)
    assert dialog.settings() == BatchPresets().default()
    bar.default_check.click()
    assert BatchPresets().default() is None
    bar._delete()
    assert dialog.settings().preset_id == "" and dialog.original_volume.value() == 67
    assert len(BatchPresets().items) == 1
    dialog.reject()
    assert original.original_volume == 13 and len(original.layers) == 3


def test_invalid_library_keeps_project_editable(qapp, home, tmp_path, monkeypatch):
    lib = BatchPresets()
    lib.root.mkdir()
    lib.path.write_text("{", encoding="utf-8")
    monkeypatch.setattr("reviewtrans.ui.pages.projects.error", lambda *a: None)
    state = AppState(SettingsStore())
    state.create_project(tmp_path, "S06")
    tab = VideosTab(state)
    tab.batch_enabled.click()
    assert not tab.batch_enabled.isChecked() and state.project.batch_settings is None
    dialog = BatchSettingsDialog(BatchSettings(), builtin_presets())
    assert not dialog.preset_bar.isEnabled()
    dialog.original_volume.setValue(44)
    assert dialog.settings().original_volume == 44
    assert lib.path.read_text(encoding="utf-8") == "{"
    dialog.reject()
    tab.close()


def test_missing_cached_image_can_be_repaired(home, tmp_path):
    lib = BatchPresets()
    original = sample(tmp_path / "logo.png")
    preset = lib.save(original, "Mẫu chung")
    lib.set_default(preset.preset_id)
    Path(preset.layers[0].image_path).unlink()
    with pytest.raises(ValueError, match="Thiếu ảnh"):
        BatchPresets().default()
    lib.save(original, preset.preset_name, preset.preset_id)
    assert BatchPresets().default() == preset


def test_open_project_does_not_replace_local_edits(qapp, home, monkeypatch):
    lib = BatchPresets()
    saved = lib.save(BatchSettings(original_volume=10), "Mẫu chung")
    saved.original_volume = 99
    dialog = BatchSettingsDialog(saved, builtin_presets())
    bar = dialog.preset_bar
    assert bar.active == saved.preset_id and dialog.original_volume.value() == 99
    monkeypatch.setattr(controls, "confirm", lambda *a: False)
    bar.default_check.click()
    assert not bar.default_check.isChecked() and BatchPresets().default() is None
    monkeypatch.setattr(controls, "confirm", lambda *a: True)
    bar._reload()
    assert dialog.original_volume.value() == 10
    bar.default_check.click()
    assert BatchPresets().default().original_volume == 10
    dialog.reject()
    assert saved.original_volume == 99
