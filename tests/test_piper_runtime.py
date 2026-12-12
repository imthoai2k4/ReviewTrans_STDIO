import hashlib
import io
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

from reviewtrans.core import model_cache, piper, piper_runtime as runtime
from reviewtrans.core.proc import StopRequested
from reviewtrans.core.providers import ProviderError


@pytest.fixture
def bundle(home, monkeypatch):
    monkeypatch.setattr(runtime, "IS_WINDOWS", True)
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for name in runtime.REQUIRED:
            archive.writestr(name, b"test")
    content = data.getvalue()
    monkeypatch.setattr(runtime, "ARCHIVE", {
        "path": "runtimes/test.zip", "size": len(content), "sha256": hashlib.sha256(content).hexdigest(),
    })
    response = Mock(status_code=200)
    response.iter_content.side_effect = lambda _: iter([content])
    get = Mock(return_value=response)
    monkeypatch.setattr(model_cache.requests, "get", get)
    monkeypatch.setattr(model_cache, "_token", lambda *_: "test")
    return get


def noop(*args):
    pass


def test_restore_locked_pinned_and_offline_repair(bundle, monkeypatch):
    with ThreadPoolExecutor(max_workers=2) as pool:
        paths = list(pool.map(lambda _: runtime.restore(noop, None), range(2)))
    assert paths[0] == paths[1] == runtime.destination()
    assert runtime.present(paths[0])
    assert bundle.call_count == 1
    assert bundle.call_args.args[0] == f"{model_cache.REPO_URL}/resolve/{runtime.REVISION}/runtimes/test.zip"
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    (paths[0] / "runtime/python.exe").unlink()
    assert not runtime.present(paths[0])
    assert runtime.present(runtime.restore(noop, None))
    assert bundle.call_count == 1


def test_invalid_archive_is_never_launched(bundle, monkeypatch):
    monkeypatch.setitem(runtime.ARCHIVE, "sha256", "0" * 64)
    session = Mock()
    monkeypatch.setattr(piper, "_Session", session)
    with pytest.raises(ProviderError, match="Piper"):
        piper.PiperWorker(runtime.destination().parent / "missing").check_runtime(restore=True)
    session.assert_not_called()
    assert not runtime.destination().exists()


def test_cancel_during_extract_does_not_publish(bundle):
    stop = threading.Event()

    def progress(_pct, msg):
        if "giải nén" in msg:
            stop.set()

    with pytest.raises(StopRequested):
        runtime.restore(progress, stop)
    assert not runtime.destination().exists()
    assert runtime.present(runtime.restore(noop, None))
    assert bundle.call_count == 1


def test_packaging_probe_does_not_download(bundle, tmp_path):
    worker = piper.PiperWorker(tmp_path / "missing")
    with pytest.raises(ProviderError, match="Thiếu bộ chạy"):
        worker.check_runtime()
    assert not bundle.called


@pytest.mark.parametrize("entry", ["../outside", "runtime/../../outside", "D:/outside", "runtime/..\\outside"])
def test_reject_unexpected_paths(entry, tmp_path):
    archive = tmp_path / "test.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr(entry, b"bad")
    with pytest.raises(ProviderError, match="Đường dẫn"):
        runtime._unpack(archive, tmp_path / "stage", noop, None)
    assert not (tmp_path / "outside").exists()
