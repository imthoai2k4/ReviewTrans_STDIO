"""Restore the pinned Windows Piper bundle without writing to the program folder."""
from __future__ import annotations

import shutil
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from uuid import uuid4

from filelock import FileLock, Timeout

from . import model_cache
from .paths import IS_WINDOWS, user_data_dir
from .proc import StopRequested
from .providers import ProviderError

REVISION = "ec7bd1aabb50e537fa3968435143957e3ba216cf"
ARCHIVE = {
    "path": "runtimes/piper-win-x64-1.8.0.zip",
    "size": 76038449,
    "sha256": "3aaa3e1d1d365f1ea10f92a7ada8118f4cd556557c59ecfcc6fdef2e888be3a2",
}
REQUIRED = (
    "worker.py", "runtime/python.exe", "runtime/python311.dll", "runtime/python311.zip",
    "runtime/Lib/site-packages/piper/voice.py", "runtime/Lib/site-packages/piper/espeakbridge.pyd",
    "runtime/Lib/site-packages/onnxruntime/capi/onnxruntime_pybind11_state.pyd",
)


def present(folder: Path) -> bool:
    return all((folder / name).is_file() for name in REQUIRED)


def destination() -> Path:
    return user_data_dir() / "piper-runtime" / ARCHIVE["sha256"][:16]


def find(bundled: Path) -> Path | None:
    if present(bundled):
        return bundled
    folder = destination()
    return folder if present(folder) else None


def _check_stop(stop):
    if stop is not None and stop.is_set():
        raise StopRequested()


def _unpack(archive, stage, progress, stop):
    with zipfile.ZipFile(archive) as package:
        files = package.infolist()
        for i, entry in enumerate(files):
            _check_stop(stop)
            name = entry.filename
            path = PurePosixPath(name)
            if (not path.parts or path.is_absolute() or ".." in path.parts or "\\" in name or ":" in name
                    or (path.parts[0] != "runtime" and name not in ("worker.py", "requirements.txt"))):
                raise ProviderError("Đường dẫn không hợp lệ trong bộ chạy Piper.")
            if entry.is_dir():
                continue
            target = stage.joinpath(*path.parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with package.open(entry) as source, target.open("xb") as output:
                shutil.copyfileobj(source, output, 1024 * 1024)
            if i % 100 == 0:
                progress(80 + 18 * i / len(files), "Đang giải nén bộ chạy Piper…")
    if not present(stage):
        raise ProviderError("Gói Piper thiếu thành phần cần thiết.")


def restore(progress, stop) -> Path:
    if not IS_WINDOWS:
        raise ProviderError("Bộ chạy Piper tự tải chỉ hỗ trợ Windows x64.")
    target = destination()
    folder = target.parent
    folder.mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(folder / "install.lock"))
    while True:
        _check_stop(stop)
        try:
            lock.acquire(timeout=0.2)
            break
        except Timeout:
            progress(0, "Đang chờ cài đặt Piper…")
    try:
        if present(target):
            return target
        archive = folder / Path(ARCHIVE["path"]).name
        progress(0, "Đang chuẩn bị bộ chạy Piper…")
        if (not archive.is_file() or archive.stat().st_size != ARCHIVE["size"]
                or model_cache._sha(archive, stop) != ARCHIVE["sha256"]):
            model_cache.cache.download_pinned(
                ARCHIVE, archive, None, stop,
                lambda n: progress(80 * n / ARCHIVE["size"], f"Tải bộ chạy Piper · {n / 1e6:.1f}/{ARCHIVE['size'] / 1e6:.1f} MB"),
                revision=REVISION,
            )
        _check_stop(stop)
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            stage = Path(tmp) / "bundle"
            _unpack(archive, stage, progress, stop)
            _check_stop(stop)
            if target.exists():
                target.rename(folder / f"incomplete-{uuid4().hex}")
            stage.rename(target)
        progress(100, "Đã khôi phục bộ chạy Piper")
        return target
    except model_cache.ModelDownloadError as exc:
        raise ProviderError(f"Không tải được bộ chạy Piper. {exc}") from exc
    except (OSError, zipfile.BadZipFile) as exc:
        raise ProviderError(f"Không cài được bộ chạy Piper. {exc}") from exc
    finally:
        lock.release()
