"""Chọn đích an toàn và công bố cặp video + SRT đã mã hoá xong."""
from __future__ import annotations

import threading
from pathlib import Path

from ..models import VideoDoc
from ..proc import StopRequested
from ..store import slugify
from . import RunContext

_publish_lock = threading.Lock()


def output_path(ctx: RunContext, doc: VideoDoc, suffix: str = "") -> Path:
    folder = ctx.store.output_dir(ctx.project)
    stem = slugify(doc.name)
    if any(ref.id != doc.id and slugify(ref.name).casefold() == stem.casefold() for ref in ctx.project.videos):
        stem += f"_{doc.id}"
    extension = "mkv" if ctx.settings.render.container == "mkv" else "mp4"
    return folder / f"{stem}{suffix}.{extension}"


def _stamp(path):
    try:
        st = path.stat()
    except FileNotFoundError:
        return None
    return st.st_ino, st.st_size, st.st_mtime_ns


def destinations(ctx, doc, output, preview):
    explicit = output is not None
    base = Path(output) if explicit else output_path(ctx, doc, "_thu" if preview else "")
    sources = {Path(p).resolve() for p in (doc.source_path, doc.srt_path) if p}
    sources.update(Path(v.source_path).resolve() for v in ctx.project.videos if v.source_path)
    index = 1
    while True:
        target = base if index == 1 else base.with_stem(f"{base.stem} ({index})")
        paths = [target] if preview else [target, target.with_suffix(".srt")]
        stamps = {p: _stamp(p) for p in paths}
        protected = any(p.resolve() in sources or p.is_symlink() or
                        (stamps[p] is not None and not p.is_file()) for p in paths)
        if not protected and not any(stamps.values()):
            return stamps
        own = doc.last_output and Path(doc.last_output).resolve() == target.resolve()
        if not protected and (explicit or own) and not preview and ctx.choose:
            # Không thay thế SRT nguồn hoặc bản xuất của tập khác, kể cả khi project đã đổi tên.
            for ref in ctx.project.videos:
                if ref.id == doc.id:
                    continue
                other = ctx.store.load_video(ref.id)
                if ((other.srt_path and Path(other.srt_path).resolve() == paths[1].resolve())
                        or (other.last_output and Path(other.last_output).resolve().with_suffix(".srt") == paths[1].resolve())):
                    protected = True
                    break
            if not protected:
                choice = ctx.choose("output", f"{doc.name} đã có bản xuất.\n{target}\n{paths[1]}")
                if choice == "replace":
                    return stamps
                if not choice:
                    raise StopRequested()
        if explicit and protected:
            raise ValueError(f"Không thể ghi đè tệp nguồn: {target}")
        explicit = False
        index += 1


def publish(staging: Path, destinations: dict) -> None:
    with _publish_lock:
        if any(_stamp(path) != stamp or path.is_symlink() for path, stamp in destinations.items()):
            raise FileExistsError("Tệp đích đã thay đổi trong lúc xuất. Hãy xuất lại.")
        previous = {}
        written = []
        try:
            for path, stamp in destinations.items():
                if stamp:
                    old = staging / ("previous-" + path.name)
                    path.replace(old)
                    previous[path] = old
            for path in destinations:
                (staging / path.name).replace(path)
                written.append(path)
        except OSError:
            for path in written:
                path.unlink(missing_ok=True)
            for path, old in previous.items():
                old.replace(path)
            raise
