from PyQt6 import QtCore, QtGui
import pytest

from reviewtrans.core.geometry import layer_rect
from reviewtrans.core.models import Layer, VideoDoc
from reviewtrans.core.paths import find_tool
from reviewtrans.core.pipeline.render import apply_layer_filters
from reviewtrans.core.proc import run_checked
from reviewtrans.core.raster import image_size, render_text_layer_png
from reviewtrans.ui.widgets.batch_settings import LayerBackdropCanvas
from reviewtrans.ui.widgets.layer_panel import LayerPanel


def drag(canvas, layer, dx, dy, alt=False):
    start = canvas.layer_widget_rect(layer).center()
    canvas._start_drag(layer, start, -1)
    event = QtGui.QMouseEvent(
        QtCore.QEvent.Type.MouseMove, start + QtCore.QPointF(dx, dy),
        QtCore.Qt.MouseButton.NoButton, QtCore.Qt.MouseButton.LeftButton,
        QtCore.Qt.KeyboardModifier.AltModifier if alt else QtCore.Qt.KeyboardModifier.NoModifier,
    )
    canvas.overlay_mouse_move(event)
    canvas.overlay_mouse_release(event)


@pytest.mark.parametrize("dx", [-1000, 1000])
@pytest.mark.parametrize("dy", [-1000, 1000])
def test_padded_logo_drag_to_corner(qapp, tmp_path, dx, dy):
    path = tmp_path / "logo.png"
    image = QtGui.QImage(160, 80, QtGui.QImage.Format.Format_ARGB32)
    image.fill(QtCore.Qt.GlobalColor.transparent)
    painter = QtGui.QPainter(image)
    painter.fillRect(20, 10, 100, 50, QtCore.Qt.GlobalColor.white)
    painter.end()
    assert image.save(str(path))
    layer = Layer(type="image", image_path=str(path), w=0.25, h=0.05)
    canvas = LayerBackdropCanvas()
    canvas.resize(640, 480)
    doc = VideoDoc(width=640, height=360, layers=[layer])
    canvas.set_document(doc, [])
    drag(canvas, layer, dx, dy)
    assert layer_rect(layer, 640, 360, (160, 80)) == (
        -20 if dx < 0 else 520, -10 if dy < 0 else 300, 160, 80,
    )
    panel = LayerPanel()
    panel.set_document(doc)
    panel.refresh_list(layer.id)
    original = layer.x, layer.y
    panel.opacity.setValue(65)
    assert (layer.x, layer.y) == original
    drag(canvas, layer, dx, dy, alt=True)
    x, y, w, h = layer_rect(layer, 640, 360, (160, 80))
    assert -120 < x < -20 if dx < 0 else 520 < x < 620
    assert -60 < y < -10 if dy < 0 else 300 < y < 350
    assert (w, h) == (160, 80)
    panel.x.setValue(-2.5)
    assert layer.x == -0.025


def test_text_edges_match_export(qapp, tmp_path):
    layer = Layer(type="text", text="Lạc Hàn Yên", w=0.5, h=0.3)
    canvas = LayerBackdropCanvas()
    canvas.set_document(VideoDoc(width=640, height=360, layers=[layer]), [])
    for delta in (-1000, 1000):
        drag(canvas, layer, delta, delta)
        path = tmp_path / "text.png"
        x, y, w, h = render_text_layer_png(layer, 640, 360, path)
        assert (w, h) == (320, 108)
        image = QtGui.QImage(str(path))
        pixels = [(x + i, y + j) for i in range(w) for j in range(h) if image.pixelColor(i, j).alpha()]
        xs, ys = zip(*pixels)
        if delta < 0:
            assert min(xs) == min(ys) == 0
        else:
            assert (max(xs), max(ys)) == (639, 359)
        canvas.grab()


def test_blur_drag_stays_inside(qapp):
    layer = Layer(type="blur", w=0.25, h=0.25)
    canvas = LayerBackdropCanvas()
    canvas.set_document(VideoDoc(width=640, height=360, layers=[layer]), [])
    drag(canvas, layer, -1000, 1000, alt=True)
    assert (layer.x, layer.y) == (0, 0.75)


@pytest.mark.skipif(not find_tool("ffmpeg"), reason="cần ffmpeg")
def test_ffmpeg_clips_without_rescaling(qapp, tmp_path):
    logo = tmp_path / "logo.png"
    image = QtGui.QImage(80, 40, QtGui.QImage.Format.Format_ARGB32)
    image.fill(QtCore.Qt.GlobalColor.white)
    painter = QtGui.QPainter(image)
    painter.fillRect(36, 16, 8, 8, QtCore.Qt.GlobalColor.black)
    painter.end()
    assert image.save(str(logo))
    layers = [
        Layer(type="image", image_path=str(logo), w=0.25, x=-20/320, y=-10/180),
        Layer(type="image", image_path=str(logo), w=0.25, x=260/320, y=150/180),
    ]
    command = [str(find_tool("ffmpeg")), "-v", "error", "-f", "lavfi", "-i", "color=black:s=320x180:d=1"]
    parts = []
    labels = iter(("[one]", "[two]"))
    output = apply_layer_filters(
        layers, "[0:v]", 320, 180, 1, tmp_path, command, ["base"], parts,
        lambda: next(labels), image_size_fn=image_size,
    )
    target = tmp_path / "frame.png"
    run_checked(command + ["-filter_complex", ";".join(parts), "-map", output, "-frames:v", "1", str(target)], "test")
    frame = QtGui.QImage(str(target))
    assert not frame.isNull()
    for x, y in [(0, 0), (59, 29), (260, 150), (319, 179), (290, 165)]:
        assert frame.pixelColor(x, y).red() > 240
    for x, y in [(60, 30), (259, 149), (20, 10), (300, 170)]:
        assert frame.pixelColor(x, y).red() < 10
