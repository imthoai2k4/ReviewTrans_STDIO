from __future__ import annotations

from pathlib import Path

from PyQt6 import QtWidgets

from ...core import hardware
from ...core.encoding import FPS, dimensions, mode_label, rate_for
from ...core.pipeline import RunContext
from ...core.pipeline.mix import plan_clips
from ...core.pipeline.runner import STEP_LABELS, ordered_steps
from ...core.pipeline.tts import needs_tts, resolve_voice, segment_key
from ...core.providers import ProviderError
from ...core.providers.tts import create_tts
from ...core.resolve import resolve
from ..jobs import run_background


def summarize_run(ctx: RunContext, ids: list[str], steps: list[str], only_missing: bool) -> str:
    steps = ordered_steps(steps)
    if "context" in steps and not ctx.project.context_auto_update:
        steps.remove("context")
    asr = subtitles = translate = tts = unknown_tts = 0
    context = ctx.store.load_context() if "tts" in steps else None
    render = ctx.settings.render
    total = estimated = skipped = limited = low = 0
    sizes = set()
    for video_id in ids:
        ctx.check_stop()
        segments = ctx.store.load_segments(video_id)
        doc = None
        if "render" in steps:
            doc = ctx.store.load_video(video_id)
            try:
                source_size = Path(doc.source_path).stat().st_size
            except OSError:
                source_size = 0
            total += source_size
            duration = doc.duration
            if doc.tracks.dub:
                duration = max(duration, max((c.start + c.length for c in plan_clips(doc, segments)), default=0))
            w, h = dimensions(render, doc.width or 1920, doc.height or 1080)
            sizes.add(f"{w}×{h}")
            if not source_size or duration <= 0:
                skipped += 1
            elif render.mode != "quality":
                rate = rate_for(render, duration, source_size)
                estimated += rate.estimated
                limited += rate.limited
                low += rate.kbps < 500 * (w * h / (1280 * 720))
        subtitles += bool(segments)
        recognize = not segments and "asr" in steps
        asr += recognize
        will_translate = "translate" in steps and (recognize or any(
            s.source.strip() and not s.locked and (not only_missing or not s.text.strip()) for s in segments
        ))
        translate += will_translate
        if "tts" not in steps:
            continue
        if will_translate:
            tts += 1
            continue
        voiced = [s for s in segments if s.text.strip()]
        if not voiced:
            continue
        if not only_missing:
            tts += 1
            continue
        doc = doc or ctx.store.load_video(video_id)
        resolved = resolve(ctx.settings, "tts", ctx.project, doc)
        if resolved.profile is None:
            unknown_tts += 1
            continue
        try:
            provider = create_tts(resolved.profile)
        except ProviderError:
            unknown_tts += 1
            continue
        for seg in voiced:
            ctx.check_stop()
            voice = resolve_voice(seg, context, provider, resolved.value)
            key = segment_key(seg, resolved.profile, voice, doc.audio.speed)
            if needs_tts(ctx, doc, seg, key):
                tts += 1
                break
    counts = [f"{len(ids)} video"]
    if "asr" in steps:
        counts.append(f"{asr} cần nhận dạng")
    counts.append(f"{subtitles} đã có phụ đề")
    if "translate" in steps:
        counts.append(f"{translate} cần dịch")
    if "tts" in steps:
        counts.append(f"{tts} cần lồng tiếng")
        if unknown_tts:
            counts.append(f"{unknown_tts} chưa xác định được cấu hình TTS")
    summary = " · ".join(counts) + "\n\nCác bước đã chọn\n" + " → ".join(STEP_LABELS[s] for s in steps)
    if ctx.project.auto_shorten:
        if "context" in steps:
            summary += "\nXin bản ngắn trong lượt cập nhật ngữ cảnh, có thể tăng token."
        if "tts" in steps:
            summary += "\nTự rút gọn nếu có bản ngắn phù hợp. TTS trực tuyến có thể tính phí giọng thử."
    if "render" in steps:
        info = hardware.load_cached()
        codec = hardware.resolve_encoder(render.codec, info)[0].codec
        if info is None and render.codec in hardware.AUTO_ORDER:
            codec = "H.265 tự động" if render.codec == "auto_hevc" else "H.264 tự động"
        frame = next(iter(sizes)) if len(sizes) == 1 else "Nhiều độ phân giải"
        audio = "AAC" if render.audio_codec == "aac" else "MP3"
        summary += (f"\n\nXuất {render.container.upper()} · {mode_label(render)} · dự kiến {codec}\n"
                    f"{frame} · FPS {FPS[render.fps]} · {audio} {render.audio_bitrate}\n")
        if skipped:
            summary += f"Thiếu thông tin nguồn của {skipped} video, chưa thể ước tính tổng dung lượng."
        else:
            summary += f"Gốc {total / 1e6:,.2f} MB"
            if render.mode == "quality":
                summary += " · Dung lượng xuất tùy nội dung."
            else:
                change = "tiết kiệm" if estimated <= total else "tăng"
                summary += f" → khoảng {estimated / 1e6:,.2f} MB · {change} {abs(total - estimated) / 1e6:,.2f} MB"
        if limited:
            summary += f"\n{limited} video bị giới hạn bitrate, dung lượng có thể lệch mục tiêu."
        if low:
            summary += f"\n{low} video có bitrate thấp so với độ phân giải. Nên xuất thử để kiểm tra độ rõ."
    return summary


def confirm_run(parent, ctx: RunContext, ids: list[str], steps: list[str], only_missing: bool) -> bool:
    dialog = QtWidgets.QDialog(parent)
    dialog.setWindowTitle("Xem trước hàng đợi")
    layout = QtWidgets.QVBoxLayout(dialog)
    label = QtWidgets.QLabel("Đang kiểm tra phụ đề và lồng tiếng…")
    label.setWordWrap(True)
    layout.addWidget(label)
    buttons = QtWidgets.QDialogButtonBox()
    submit = buttons.addButton("Đưa vào hàng đợi", buttons.ButtonRole.AcceptRole)
    buttons.addButton("Hủy", buttons.ButtonRole.RejectRole)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    submit.setEnabled(False)
    dialog.resize(560, 310 if "render" in steps else 160)

    def ready(summary):
        if not ctx.stop_event.is_set():
            label.setText("Dự kiến\n" + summary)
            submit.setEnabled(True)

    def failed(message):
        if not ctx.stop_event.is_set():
            label.setText(f"Không đọc được dữ liệu video: {message}")

    run_background(lambda *_: summarize_run(ctx, ids, steps, only_missing), ready, failed)
    try:
        return dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted
    finally:
        ctx.stop_event.set()
