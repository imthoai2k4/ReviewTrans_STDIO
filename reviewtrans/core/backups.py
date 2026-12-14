"""Mốc dữ liệu project. Chỉ khôi phục những tệp JSON do ứng dụng quản lý."""
from __future__ import annotations

import gzip
import json
from datetime import datetime
from pathlib import Path
from zlib import error as ZlibError

from .store import (
    CONTEXT_FILE, PROJECT_FILE, SEGMENTS_FILE, VIDEO_FILE, ProjectDataError, ProjectStore,
    _read_json, _replace_bytes, _validate, _write_lock,
)

MAX_COUNT = 10
MAX_BYTES = 128 * 1024 * 1024


def snapshots(store: ProjectStore) -> list[Path]:
    pattern = "project-" + "[0-9]" * 8 + "-" + "[0-9]" * 6 + "-" + "[0-9]" * 6 + ".json.gz"
    return sorted((p for p in (store.root / "backups").glob(pattern) if p.is_file() and not p.is_symlink()),
                  reverse=True)


def _paths(store, project):
    yield store.root / PROJECT_FILE
    yield store.root / CONTEXT_FILE
    for ref in project.get("videos", []):
        folder = store.video_dir(ref["id"])
        yield folder / VIDEO_FILE
        yield folder / SEGMENTS_FILE


def _snapshot(store: ProjectStore) -> dict:
    project = _read_json(store.root / PROJECT_FILE, None)
    if project is None:
        raise ProjectDataError(f"Thiếu {store.root / PROJECT_FILE}")
    files = {}
    for path in _paths(store, project):
        data = _read_json(path, None)
        if data is None:
            raise ProjectDataError(f"Thiếu {path}. Không thể tạo bản sao đầy đủ.")
        files[path.relative_to(store.root).as_posix()] = data
    return files


def backup(store: ProjectStore, *, protect: Path | None = None) -> Path:
    with _write_lock:
        files = _snapshot(store)
        blob = gzip.compress(json.dumps(files, ensure_ascii=False).encode("utf-8"), compresslevel=3)
        reserved = protect.stat().st_size if protect else 0
        if len(blob) + reserved > MAX_BYTES:
            raise OSError("Không đủ hạn mức 128 MiB cho bản sao an toàn. Hãy sao lưu thư mục project thủ công.")
        target = store.root / "backups" / datetime.now().strftime("project-%Y%m%d-%H%M%S-%f.json.gz")
        _replace_bytes(target, blob)
        used, count = len(blob) + reserved, 1 + int(protect is not None)
        for item in snapshots(store):
            if item in (target, protect):
                continue
            size = item.stat().st_size
            if count >= MAX_COUNT or used + size > MAX_BYTES:
                item.unlink()
            else:
                used += size
                count += 1
        return target


def restore(store: ProjectStore, snapshot: Path) -> list[str]:
    """Xác thực toàn bộ trước khi ghi. Trả về những câu thiếu âm thanh."""
    with _write_lock:
        if snapshot not in snapshots(store) or snapshot.is_symlink():
            raise ProjectDataError("Mốc khôi phục không thuộc project này.")
        try:
            with gzip.open(snapshot, "rt", encoding="utf-8") as fh:
                files = json.load(fh)
            project = _validate(store.root / PROJECT_FILE, files[PROJECT_FILE])
            paths = list(_paths(store, project))
            payload = {}
            missing = []
            names = {ref["id"]: ref.get("name", ref["id"]) for ref in project.get("videos", [])}
            for video_id in names:
                store._video_delete_path(video_id)  # Không khôi phục qua junction ra ngoài project.
            for path in paths:
                key = path.relative_to(store.root).as_posix()
                data = _validate(path, files[key])
                if path.name == SEGMENTS_FILE:
                    for seg in data:
                        voice = seg.get("tts_file")
                        if voice and not (path.parent / "cache" / "tts" / voice).is_file():
                            missing.append(f"{names[path.parent.name]} · câu #{seg.get('id')}")
                payload[path] = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        except (KeyError, TypeError, ValueError, EOFError, ZlibError, gzip.BadGzipFile) as exc:
            raise ProjectDataError(f"Mốc khôi phục không hợp lệ: {snapshot}\n{exc}") from exc

        previous = {p: p.read_bytes() if p.exists() else None for p in paths}
        try:
            backup(store, protect=snapshot)
        except ProjectDataError:
            # Cho phép cứu project có JSON lỗi. Giữ nguyên các byte hỏng để đối chiếu.
            damaged = {p.relative_to(store.root).as_posix(): b.hex() for p, b in previous.items() if b is not None}
            quarantine = snapshot.parent / datetime.now().strftime("damaged-%Y%m%d-%H%M%S-%f.json.gz")
            _replace_bytes(quarantine, gzip.compress(json.dumps(damaged).encode("utf-8")))
        written = []
        try:
            for path in reversed(paths):  # project.json được công bố sau cùng
                _replace_bytes(path, payload[path])
                written.append(path)
        except OSError:
            for path in reversed(written):
                if previous[path] is None:
                    path.unlink(missing_ok=True)
                else:
                    _replace_bytes(path, previous[path])
            raise
        return missing
