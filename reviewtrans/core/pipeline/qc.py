"""Kiểm tra dữ liệu hiện tại. Không chạy dịch, tạo giọng hoặc sửa project."""
from __future__ import annotations

import os
import re
import shutil
from collections import Counter
from dataclasses import dataclass, replace
from math import isfinite
from pathlib import Path

from ..audio_quality import audio_quality_error
from ..encoding import rate_for
from ..models import ProjectContext, Segment, VideoDoc
from ..proc import probe
from . import RunContext
from .mix import plan_clips
from .tts import stale_voices


@dataclass(frozen=True)
class Issue:
    kind: str
    detail: str
    segment: Segment | None = None
    blocking: bool = False


@dataclass
class Report:
    video_id: str
    name: str
    source: str
    issues: list[Issue]

    @property
    def blocked(self) -> bool:
        return any(i.blocking for i in self.issues)


_SCRIPTS = {
    "han": re.compile(r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U0002FA1F]"),
    "kana": re.compile(r"[\u3041-\u3096\u30a1-\u30fa]"),
    "ko": re.compile(r"[가-힣ㄱ-ㆎ]"), "ru": re.compile(r"[А-Яа-яЁё]"),
    "th": re.compile(r"[\u0e01-\u0e4e]"), "hi": re.compile(r"[\u0900-\u0963]"),
}
_LANG = {"zh": ("han",), "zh-tw": ("han",), "ja": ("han", "kana")}


def _source_check(ctx: RunContext, doc: VideoDoc, context: ProjectContext):
    src = doc.source_language or ctx.project.source_language
    dst = ctx.project.target_language
    candidates = _SCRIPTS if src == "auto" else _LANG.get(src, (src,))
    scripts = [pat for key, pat in _SCRIPTS.items() if key in candidates and key not in _LANG.get(dst, (dst,))]
    kept = sorted({e.target.strip() for e in [*context.characters, *context.glossary]
                   if e.locked and e.target.strip() and any(p.search(e.target) for p in scripts)},
                  key=len, reverse=True)
    allowed = re.compile("|".join(map(re.escape, kept))) if kept else None

    def leftover(seg):
        text = allowed.sub("", seg.text) if allowed else seg.text
        for pattern in scripts:
            if src != "auto" or pattern.search(seg.source):
                match = pattern.search(text)
                if match:
                    return match.group()
        return ""
    return leftover


def _overlaps(intervals, label: str) -> list[Issue]:
    """Các khoảng đã xếp theo thời điểm bắt đầu. Giữ khoảng kết thúc muộn nhất."""
    found = {}
    longest = None
    for start, end, seg in intervals:
        if longest and start < longest[0] - 1e-6:
            other = longest[1]
            for a, b in ((seg, other), (other, seg)):
                found[id(a)] = Issue(label, f"Chồng với câu #{b.id}", a)
        if not longest or end > longest[0]:
            longest = end, seg
    return list(found.values())


def check_lines(ctx: RunContext, doc: VideoDoc, segments: list[Segment], context: ProjectContext,
                *, deep: bool) -> tuple[list[Issue], float]:
    """Kiểm tra nhanh lúc xuất. Chỉ đọc nội dung từng WAV khi người dùng yêu cầu quét sâu."""
    issues = []
    leftover = _source_check(ctx, doc, context)
    stale = {id(s) for s in stale_voices(ctx, doc, segments, context=context)} if deep else set()
    folder = ctx.store.video_dir(doc.id) / "cache" / "tts"
    ordered = []
    audible = []
    for s in segments:
        ctx.check_stop()
        if s.source.strip() and not s.text.strip():
            issues.append(Issue("Chưa dịch", s.source, s))
        elif letter := leftover(s):
            issues.append(Issue("Còn chữ nguồn", f"'{letter}' trong {s.text}", s))
        if not (isfinite(s.start) and isfinite(s.end) and s.end > s.start):
            # Bản ghi văn bản chưa được đánh số và chưa căn giờ vẫn có thể xuất SRT.
            untimed = s.id == 0 and s.start == s.end == 0
            issues.append(Issue("Sai thời gian", "Cần mốc kết thúc sau mốc bắt đầu.", s, not untimed))
            continue
        ordered.append((s.start, s.end, s))
        if s.start < 0 or (doc.duration > 0 and s.end > doc.duration + 0.001):
            issues.append(Issue("Ngoài video", f"{s.start:.3f}–{s.end:.3f} s · Video {doc.duration:.3f} s", s))
        if not doc.tracks.dub:
            continue
        problem = None
        if s.tts_error or not s.tts_file or (deep and not (folder / s.tts_file).is_file()):
            if s.text.strip():
                problem = Issue("Thiếu giọng", s.tts_error or "Chưa có WAV hoặc tệp đã bị xóa.", s)
        elif id(s) in stale:
            problem = Issue("Giọng cũ", "Nội dung hoặc cấu hình giọng đã đổi.", s)
        elif not isfinite(s.tts_duration) or s.tts_duration <= 0:
            problem = Issue("Lỗi giọng", "Thời lượng giọng không hợp lệ.", s)
        elif deep:
            reason = audio_quality_error(folder / s.tts_file, s.text, doc.audio.speed, ctx.project.target_language)
            if reason:
                problem = Issue("Lỗi giọng", reason, s)
            elif not s.tts_key:
                issues.append(Issue("Chưa xác minh giọng", "Tệp cũ chưa có mã đối chiếu.", s))
        if problem:
            issues.append(problem)
        # Giữ mốc câu không phát để tính đúng khoảng nghỉ.
        audible.append(replace(s, tts_file="") if problem else s)

    issues.extend(_overlaps(sorted(ordered, key=lambda item: item[0]), "Chồng phụ đề"))
    end = doc.duration
    clips = plan_clips(doc, audible) if audible else []
    for c in clips:
        s = c.segment
        finish = c.start + c.length
        end = max(end, finish)
        if doc.audio.fit_mode == "fit":
            if c.too_long:
                label = "Đã khóa" if s.locked else "Cần rút gọn"
                issues.append(Issue("Vượt tốc độ", f"{label} · Cần {c.needed:.2f}× · Tối đa {c.limit:.2f}×", s))
            if c.delay > 0.05:
                issues.append(Issue("Giọng bị trễ", f"Trễ {c.delay:.2f} s từ câu #{c.delayed_by}.", s))
        if doc.duration > 0 and finish > doc.duration + 0.05:
            issues.append(Issue("Giọng vượt video", f"Vượt {finish - doc.duration:.2f} s, sẽ giữ khung hình cuối.", s))
    issues.extend(_overlaps(((c.start, c.start + c.length, c.segment) for c in clips), "Chồng giọng"))
    return issues, end


def _space(folder: Path, required: int, reserved: Counter) -> Issue | None:
    try:
        existing = folder.absolute()
        while not existing.exists() and existing != existing.parent:
            existing = existing.parent
        if not existing.is_dir() or not os.access(existing, os.W_OK):
            return Issue("Đường dẫn không ghi được", str(folder), blocking=True)
        device = existing.stat().st_dev
        free = shutil.disk_usage(existing).free
        reserved[device] += required
        if not free or reserved[device] > free:
            return Issue("Dung lượng trống", f"{folder} · Còn {free / 1e6:.1f} MB, "
                         f"dự kiến cần {reserved[device] / 1e6:.1f} MB trên ổ này.", blocking=not free)
    except (OSError, ValueError) as exc:
        return Issue("Không kiểm tra được ổ đĩa", f"{folder} · {exc}")
    return None


def scan(ctx: RunContext, ids: list[str], *, batch: bool = False) -> list[Report]:
    """Quét độc lập theo tập. Không tạo thư mục hay hỏi lựa chọn ghi đè."""
    context = ctx.store.load_context()
    preset = ctx.project.batch_settings if batch else None
    render = preset.render if preset and preset.enabled and preset.render else ctx.settings.render
    names = {v.id: v.name for v in ctx.project.videos}
    reports = []
    reserved = Counter()
    for n, vid in enumerate(ids):
        ctx.check_stop()
        report = Report(vid, names.get(vid, vid), "", [])
        reports.append(report)
        ctx.progress(100 * n / len(ids), f"Đang kiểm tra {n + 1}/{len(ids)} · {report.name}")
        try:
            doc = ctx.store.load_video(vid)
            report.source = doc.source_path
            segments = ctx.store.load_segments(vid)
            if preset and preset.enabled:
                doc.apply_batch_settings(preset)
            source = Path(doc.source_path)
            if not source.is_file():
                report.issues.append(Issue("Thiếu video nguồn", str(source), blocking=True))
                continue
            media = probe(source)
            if not media.has_video:
                report.issues.append(Issue("Không đọc được hình", str(source), blocking=True))
                continue
            if media.duration > 0:
                doc.duration = media.duration
            issues, seconds = check_lines(ctx, doc, segments, context, deep=True)
            report.issues.extend(issues)
            if not segments:
                report.issues.append(Issue("Chưa có câu", "Kiểm tra phụ đề hoặc chạy nhận dạng."))
            if report.blocked:
                continue
            estimate = rate_for(render, seconds, source.stat().st_size).estimated
            # mix.wav stereo 48 kHz, dub mono 44,1 kHz, PCM 16 bit.
            cache = ctx.store.video_dir(vid) / "cache"
            wav = int(seconds * (192000 + (88200 if doc.tracks.dub else 0)))
            space_issues = {}
            for folder, size in ((cache, wav), (ctx.store.output_folder(ctx.project), estimate)):
                issue = _space(folder, size, reserved)
                if issue:
                    if issue.kind not in space_issues or not space_issues[issue.kind].blocking:
                        space_issues[issue.kind] = issue
            report.issues.extend(space_issues.values())
        except (OSError, ValueError, OverflowError) as exc:
            report.issues.append(Issue("Lỗi dữ liệu", str(exc), blocking=True))
    return reports


def check_export(ctx: RunContext, doc: VideoDoc, segments: list[Segment], folder: Path) -> None:
    """Chạy trên luồng xuất sau khi đã chọn các giọng dùng cho bản trộn."""
    issues, _ = check_lines(ctx, doc, segments, ctx.store.load_context(), deep=False)
    if not Path(doc.source_path).is_file():
        issues.append(Issue("Thiếu video nguồn", doc.source_path, blocking=True))
    issue = _space(folder, 0, Counter())
    if issue:
        issues.append(issue)
    if issues:
        counts = Counter(i.kind for i in issues)
        ctx.log("QC · " + " · ".join(f"{kind} ({count})" for kind, count in counts.items()))
    for issue in issues:
        if issue.blocking:
            where = f" · câu #{issue.segment.id}" if issue.segment else ""
            raise ValueError(f"QC · {issue.kind}{where} — {issue.detail}")
