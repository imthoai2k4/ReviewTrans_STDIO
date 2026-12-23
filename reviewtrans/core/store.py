from __future__ import annotations

import json
import re
import shutil
import threading
from dataclasses import fields
from pathlib import Path
from typing import Callable

from .models import (
    Project,
    ProjectContext,
    Segment,
    VideoDoc,
    VideoRef,
    from_dict,
    now,
    to_dict,
)

PROJECT_FILE = "project.json"
CONTEXT_FILE = "context.json"
VIDEO_FILE = "video.json"
SEGMENTS_FILE = "segments.json"
_SEGMENT_FIELDS = tuple(f.name for f in fields(Segment) if f.name != "shortening")

_write_lock = threading.RLock()


class ProjectDataError(OSError):
    """Dữ liệu hiện có không thể dùng an toàn."""


def _validate(path: Path, data):
    if path.name == SEGMENTS_FILE:
        if not isinstance(data, list) or any(not isinstance(s, dict) for s in data):
            raise ValueError("Danh sách câu không hợp lệ")
    elif not isinstance(data, dict):
        raise ValueError("Cần một đối tượng JSON")
    elif path.name == PROJECT_FILE:
        videos = data.get("videos", [])
        if not isinstance(videos, list):
            raise ValueError("Danh sách video không hợp lệ")
        ids = set()
        for ref in videos:
            key = ref.get("id") if isinstance(ref, dict) else None
            if not isinstance(key, str) or not re.fullmatch(r"[\w-]+", key) or key in ids:
                raise ValueError("Mã video thiếu, trùng hoặc không hợp lệ")
            ids.add(key)
    elif path.name == VIDEO_FILE and data.get("id") != path.parent.name:
        raise ValueError("Mã video không khớp thư mục")
    elif path.name == CONTEXT_FILE:
        for field in ("characters", "glossary", "episodes", "suggestions", "changelog"):
            values = data.get(field, [])
            if not isinstance(values, list) or any(not isinstance(item, dict) for item in values):
                raise ValueError(f"Trường {field} không hợp lệ")
    return data


def _read_json(path: Path, default):
    try:
        return _validate(path, json.loads(path.read_text(encoding="utf-8-sig")))
    except FileNotFoundError:
        return default
    except (OSError, ValueError, RecursionError) as exc:
        raise ProjectDataError(
            f"Không đọc được {path}. Đã chặn ghi đè. Hãy kiểm tra quyền đọc hoặc "
            f"chọn Sao lưu / Khôi phục trong trang Project.\n{exc}"
        ) from exc


def _replace_bytes(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(content)
    tmp.replace(path)


def _write_json(path: Path, data) -> None:
    with _write_lock:
        _read_json(path, None)  # Cả khi tệp hỏng sau lúc mở, không ghi đè bằng bản trong RAM.
        _validate(path, data)
        _replace_bytes(path, json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"))


def slugify(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip().strip(".")
    return cleaned or "Project"


class ProjectStore:
    """Đọc/ghi một thư mục project trên đĩa."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    # ------------------------------------------------------------ project

    @classmethod
    def create(cls, parent: Path, name: str) -> tuple["ProjectStore", Project]:
        parent = Path(parent)
        parent.mkdir(parents=True, exist_ok=True)
        base = slugify(name)
        folder = parent / base
        counter = 2
        while folder.exists():
            folder = parent / f"{base} ({counter})"
            counter += 1
        folder.mkdir(parents=True)
        store = cls(folder)
        project = Project(name=name)
        store.save_project(project)
        store.save_context(ProjectContext())
        return store, project

    @classmethod
    def open(cls, path: str | Path) -> "ProjectStore":
        path = Path(path)
        if path.is_file():
            path = path.parent
        if not (path / PROJECT_FILE).exists():
            raise FileNotFoundError(f"Không phải thư mục project: {path}")
        return cls(path)

    @staticmethod
    def is_project_dir(path: Path) -> bool:
        return (Path(path) / PROJECT_FILE).is_file()

    def load_project(self) -> Project:
        data = _read_json(self.root / PROJECT_FILE, None)
        if data is None:
            raise FileNotFoundError(self.root / PROJECT_FILE)
        return from_dict(Project, data)

    def save_project(self, project: Project) -> None:
        project.updated_at = now()
        _write_json(self.root / PROJECT_FILE, to_dict(project))

    def load_context(self) -> ProjectContext:
        return from_dict(ProjectContext, _read_json(self.root / CONTEXT_FILE, {}))

    def save_context(self, context: ProjectContext) -> None:
        _write_json(self.root / CONTEXT_FILE, to_dict(context))

    def update_context(self, transform: Callable[[ProjectContext], ProjectContext]) -> ProjectContext:
        """Đọc, gộp và ghi trong cùng khoá, kể cả giữa UI và worker khác nhau."""
        with _write_lock:
            current = self.load_context()
            updated = transform(current)
            updated.revision = current.revision + 1
            self.save_context(updated)
            return updated

    def output_folder(self, project: Project) -> Path:
        return Path(project.output_dir) if project.output_dir else self.root / "output"

    def output_dir(self, project: Project) -> Path:
        path = self.output_folder(project)
        path.mkdir(parents=True, exist_ok=True)
        return path

    # ------------------------------------------------------------ videos

    def video_dir(self, video_id: str) -> Path:
        return self.root / "videos" / video_id

    def cache_dir(self, video_id: str) -> Path:
        path = self.video_dir(video_id) / "cache"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def tts_dir(self, video_id: str) -> Path:
        path = self.cache_dir(video_id) / "tts"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def load_video(self, video_id: str) -> VideoDoc:
        data = _read_json(self.video_dir(video_id) / VIDEO_FILE, None)
        if data is None:
            raise FileNotFoundError(f"Thiếu dữ liệu video {video_id}")
        return from_dict(VideoDoc, data)

    def save_video(self, doc: VideoDoc) -> None:
        doc.updated_at = now()
        _write_json(self.video_dir(doc.id) / VIDEO_FILE, to_dict(doc))

    def load_segments(self, video_id: str) -> list[Segment]:
        data = _read_json(self.video_dir(video_id) / SEGMENTS_FILE, [])
        return [from_dict(Segment, item) for item in data if isinstance(item, dict)]

    def save_segments(self, video_id: str, segments: list[Segment]) -> None:
        # Câu thông thường chỉ có các trường vô hướng. Không sao chép sâu cả lô
        # sau từng nhóm TTS, chỉ chuyển phần lịch sử lồng nhau khi có.
        rows = []
        for s in segments:
            row = {name: getattr(s, name) for name in _SEGMENT_FIELDS}
            if s.shortening is not None:
                row["shortening"] = to_dict(s.shortening)
            rows.append(row)
        _write_json(self.video_dir(video_id) / SEGMENTS_FILE, rows)

    def save_if_unchanged(self, video_id: str, expected: list[Segment], updated: list[Segment]) -> bool:
        with _write_lock:
            if self.load_segments(video_id) != expected:
                return False
            self.save_segments(video_id, updated)
            return True

    def add_video(self, project: Project, source_path: str, info=None) -> VideoDoc:
        source = Path(source_path)
        doc = VideoDoc(name=source.stem, source_path=str(source))
        doc.apply_template(project.template)
        if info is not None:
            doc.duration = info.duration
            doc.width = info.width
            doc.height = info.height
            doc.fps = info.fps
            doc.has_audio = info.has_audio
        self.save_video(doc)
        self.save_segments(doc.id, [])
        project.videos.append(VideoRef(id=doc.id, name=doc.name, source_path=doc.source_path))
        self.save_project(project)
        return doc

    def remove_video(self, project: Project, video_id: str, delete_files: bool = True) -> None:
        self.remove_videos(project, [video_id], delete_files=delete_files)

    def remove_videos(self, project: Project, video_ids: list[str], delete_files: bool = True) -> list[str]:
        """Bỏ nhiều video bằng một lần ghi project; có thể dọn file ở luồng nền sau."""
        selected = set(video_ids)
        removed = [ref.id for ref in project.videos if ref.id in selected]
        if not removed:
            return []
        for video_id in removed:
            if not video_id or Path(video_id).name != video_id or video_id in (".", ".."):
                raise ValueError("Đường dẫn dữ liệu video không hợp lệ.")
            if delete_files:
                self._video_delete_path(video_id)
        original = project.videos
        project.videos = [ref for ref in original if ref.id not in selected]
        try:
            self.save_project(project)
        except OSError:
            project.videos = original
            raise
        if delete_files:
            for video_id in removed:
                self.delete_video_files(video_id)
        return removed

    def _video_delete_path(self, video_id: str) -> Path:
        videos = (self.root / "videos").resolve()
        target = self.video_dir(video_id).resolve()
        if not video_id or videos != self.root.resolve() / "videos" or target.parent != videos or target != videos / video_id:
            raise ValueError("Đường dẫn dữ liệu video không hợp lệ.")
        return target

    def delete_video_files(self, video_id: str) -> None:
        target = self._video_delete_path(video_id)
        try:
            shutil.rmtree(target)
        except FileNotFoundError:
            pass

    def sync_ref(self, project: Project, doc: VideoDoc) -> None:
        for ref in project.videos:
            if ref.id == doc.id:
                ref.name = doc.name
                ref.source_path = doc.source_path

    def cache_size(self) -> int:
        total = 0
        videos = self.root / "videos"
        if videos.exists():
            for path in videos.rglob("*"):
                if path.is_file() and "cache" in path.parts:
                    total += path.stat().st_size
        return total

    def clear_cache(self, video_id: str | None = None, keep_tts: bool = True) -> None:
        targets = [self.video_dir(video_id)] if video_id else list((self.root / "videos").glob("*"))
        for vdir in targets:
            cache = vdir / "cache"
            if not cache.exists():
                continue
            for item in cache.iterdir():
                if keep_tts and item.name == "tts":
                    continue
                if item.is_dir():
                    shutil.rmtree(item, ignore_errors=True)
                else:
                    item.unlink(missing_ok=True)
