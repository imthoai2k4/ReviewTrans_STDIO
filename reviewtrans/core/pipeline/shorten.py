"""Rút lời thoại theo lịch phát. Không gọi dịch vụ ngôn ngữ từ bước TTS."""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import replace
from math import isfinite
from statistics import median

from ..audio_quality import speech_units
from ..context import normalized
from ..models import ProjectContext, Segment, Shortening, VideoDoc
from ..proc import StopRequested
from ..providers import ProviderError
from . import RunContext, tts
from .mix import plan_clips, speech_windows


def _basis(seg: Segment) -> str:
    # Không phụ thuộc WAV, vì đề xuất về trước khi có giọng.
    data = [seg.id, float(seg.start), float(seg.end), seg.source, seg.text, seg.speaker, seg.voice]
    return hashlib.sha256(json.dumps(data, ensure_ascii=False).encode()).hexdigest()


def pending(seg: Segment) -> str:
    item = seg.shortening
    if item and not seg.locked and not item.original and item.basis == _basis(seg):
        return item.text
    return ""


def restored(seg: Segment) -> Segment | None:
    item = seg.shortening
    if not item or not item.original or seg.locked or item.basis != _basis(seg):
        return None
    return replace(seg, text=item.original, tts_file=item.old_file, tts_key=item.old_key,
                   tts_duration=item.old_duration, tts_error="", shortening=None)


def accepted(old: Segment, draft: Segment, *, automatic: bool) -> Segment:
    """Gắn lịch sử vào đúng câu, lưu trong cùng một lần ghi segments.json."""
    if old.locked or draft.locked or old.id != draft.id or not draft.tts_file or draft.tts_error:
        raise ValueError("Không thể áp dụng bản rút gọn.")
    history = Shortening(_basis(draft), draft.text, old.text, old.tts_file, old.tts_key,
                         old.tts_duration, automatic)
    return replace(draft, shortening=history)


def context_inputs(lines: list[Segment]) -> list[Segment]:
    """Chỉ tái sử dụng ngữ cảnh nếu chính lượt cập nhật đó đã cho cả hai bản."""
    result = []
    for s in lines:
        item = s.shortening
        if item and item.automatic and item.original and item.basis == _basis(s):
            s = replace(s, text=item.original)
        result.append(s)
    return result


def predict(ctx: RunContext, doc: VideoDoc, lines: list[Segment],
            context: ProjectContext) -> dict[int, float]:
    """Chỉ chọn ứng viên cho prompt. Quyết định áp dụng phải dùng thời lượng WAV."""
    if not ctx.project.auto_shorten or not doc.tracks.dub:
        return {}
    try:
        resolved = tts.tts_resolved(ctx, doc)
        provider = tts.create_tts(resolved.profile)
    except (ProviderError, ValueError):
        return {}
    lang, speed = ctx.project.target_language, doc.audio.speed
    samples = defaultdict(list)
    voices = {}
    measured = {}

    def collect(video_id, segments):
        folder = ctx.store.video_dir(video_id) / "cache" / "tts"
        for s in segments:
            voice = tts.resolve_voice(s, context, provider, resolved.value)
            if video_id == doc.id:
                voices[id(s)] = voice
            if (s.tts_file and s.tts_duration > 0 and isfinite(s.tts_duration) and not s.tts_error
                    and s.tts_key == tts.segment_key(s, resolved.profile, voice, speed)
                    and (folder / s.tts_file).is_file()):
                if video_id == doc.id:
                    measured[id(s)] = s.tts_duration
                units = speech_units(s.text, lang)
                if units:
                    samples[voice].append(units / s.tts_duration)

    collect(doc.id, lines)
    position = next((i for i, video in enumerate(ctx.project.videos) if video.id == doc.id), 0)
    if position and any(len(samples[voice]) < 3 for voice in set(voices.values())):
        previous = ctx.project.videos[position - 1].id
        try:
            collect(previous, ctx.store.load_segments(previous))
        except OSError:
            ctx.log("Không có mẫu tốc độ từ tập trước. Dùng ước tính ban đầu.")
    rates = {voice: median(values) for voice, values in samples.items() if len(values) >= 3}
    windows = {}
    counts = Counter(s.id for s in lines)
    for s, end, conflict in speech_windows(doc, lines):
        if (conflict or s.locked or not s.text.strip() or not s.source.strip() or counts[s.id] != 1
                or (s.shortening and s.shortening.original and s.shortening.basis == _basis(s))):
            continue
        limit = max(1.0, doc.audio.max_speed) if doc.audio.fit_mode == "fit" else 1.0
        seconds = (end - s.start) * limit
        # Dự báo ban đầu khi chưa có mẫu giọng. Không đọc thêm WAV để dự báo.
        rate = rates.get(voices[id(s)], 4.5 * max(0.25, speed))
        estimate = measured.get(id(s), speech_units(s.text, lang) / max(0.1, rate))
        if isfinite(seconds) and 0 < seconds < estimate:
            windows[s.id] = round(seconds, 3)
    return windows


def prompt_suffix(windows: dict[int, float]) -> str:
    if not windows:
        return ""
    return (
        '\nOptional extra JSON key "shortened": [{"id":1,"text":"..."}]. '
        'For the listed ids only, give at most one shorter spoken alternative in the TARGET language. '
        'Keep the complete meaning, speaker, addressee, names, numbers, negation and glossary. '
        'Never move content between lines. Omit unsafe alternatives. Do not repeat unchanged lines. '
        'Max duration in seconds before playback speedup by id: ' + json.dumps(windows)
    )


def alternatives(data: dict, windows: dict[int, float]) -> dict[int, str]:
    raw = data.get("shortened")
    if not isinstance(raw, list):
        return {}
    rows = [r for r in raw if isinstance(r, dict) and type(r.get("id")) is int and r["id"] in windows]
    counts = Counter(r["id"] for r in rows)
    return {r["id"]: r["text"].strip() for r in rows
            if counts[r["id"]] == 1 and isinstance(r.get("text"), str) and r["text"].strip()}


def preserves_details(text: str, shorter: str, context: ProjectContext, lang: str) -> bool:
    """Chặn các thay đổi có thể kiểm tra cục bộ, không suy đoán độ tương đồng ngữ nghĩa."""
    if not shorter.strip() or not shorter.isprintable() or len(shorter) > 2 * len(text):
        return False
    if not 0 < speech_units(shorter, lang) < speech_units(text, lang):
        return False
    old, new = normalized(text), normalized(shorter)
    numbers = r"\d+(?:[.,:/]\d+)*%?"
    if re.findall(numbers, old) != re.findall(numbers, new):
        return False
    if lang.split("-")[0] == "vi":
        protected = r"\b(?:không|đừng|chưa|chẳng|chớ|chả|cấm|nghìn|ngàn|triệu|tỷ|tỉ|trăm)\b"
        if re.findall(protected, old) != re.findall(protected, new):
            return False
    for entry in [*context.characters, *context.glossary]:
        name = normalized(entry.target)
        if name and name in old and name not in new:
            return False
    return True


def remember(lines: list[Segment], suggestions: dict[int, str], context: ProjectContext, lang: str) -> None:
    for s in lines:
        if s.shortening and s.shortening.original and s.shortening.basis == _basis(s):
            continue
        text = suggestions.get(s.id, "")
        s.shortening = None
        if not s.locked and preserves_details(s.text, text, context, lang):
            s.shortening = Shortening(_basis(s), text)


def preview(ctx: RunContext, doc: VideoDoc, seg: Segment, text: str) -> Segment:
    if seg.locked or not text.strip() or text.strip() == seg.text.strip():
        raise ValueError("Cần bản dịch khác cho câu chưa khóa.")
    draft = replace(seg, text=text.strip(), shortening=None, tts_file="", tts_key="", tts_duration=0, tts_error="")
    done, failed = tts.run_tts(ctx, doc, [draft], targets=[draft], keep_previous=True, single_attempt=True)
    if failed or done != 1:
        raise ProviderError(draft.tts_error or "Không tạo được giọng thử.")
    return draft


def discard(ctx: RunContext, doc: VideoDoc, draft: Segment) -> None:
    """Chỉ nhận bản nháp vừa tạo, không nhận tệp âm gốc."""
    if draft.tts_file:
        tts._remove_cached_file(ctx.store.tts_dir(doc.id) / draft.tts_file, ctx)


def auto_shorten(ctx: RunContext, doc: VideoDoc, lines: list[Segment]) -> int:
    if not ctx.project.auto_shorten or not doc.tracks.dub:
        return 0
    if not any(s.shortening and not s.shortening.original for s in lines):
        return 0
    context = ctx.store.load_context()
    changed = 0
    indices = {id(s): i for i, s in enumerate(lines)}
    # Giảm độ dài không thể biến một câu vừa đúng giờ thành câu tự vượt khe.
    for clip in plan_clips(doc, lines):
        s = clip.segment
        if not clip.too_long or s.locked:
            continue
        ctx.check_stop()
        text = pending(s)
        if not text:
            ctx.log(f"Câu #{s.id} quá dài, chưa có bản ngắn phù hợp.")
            continue
        # Tiêu thụ một lần, kể cả khi giọng thử không đạt. Giữ nguyên WAV gốc.
        s.shortening = None
        if not preserves_details(s.text, text, context, ctx.project.target_language):
            continue
        draft = None
        try:
            draft = preview(ctx, doc, s, text)
            ctx.check_stop()
            i = indices[id(s)]
            trial = lines.copy()
            trial[i] = draft
            new = next(c for c in plan_clips(doc, trial) if c.segment is draft)
            if (s.locked or new.excess > 0.001 or draft.tts_duration >= s.tts_duration
                    or tts.stale_voices(ctx, doc, [draft])):
                ctx.log(f"Câu #{s.id} chưa vừa hoặc giọng đã đổi. Giữ bản cũ.")
                continue
            lines[i] = accepted(s, draft, automatic=True)
            changed += 1
            draft = None
            ctx.log(f"Đã rút câu #{s.id} từ {s.tts_duration:.2f} s xuống {new.segment.tts_duration:.2f} s.")
        except StopRequested:
            raise
        except (ProviderError, OSError, ValueError, RuntimeError) as exc:
            ctx.log(f"Giữ bản cũ câu #{s.id}. Không tạo được bản ngắn ({exc}).")
        finally:
            if draft is not None:
                discard(ctx, doc, draft)
    return changed
