from __future__ import annotations

import threading
import time

from ..config import ProviderProfile, THINKING_OPTIONS
from ..context import (
    UPDATE_SYSTEM, build_update_prompt, context_before_video, context_block, context_fingerprint,
    extract_json, glossary_pairs, merge_update, parent_fingerprint, summary_position, validate_update,
)
from ..context_merge import merge_context_edits
from ..models import ContextEpisode, Segment, VideoDoc, clone
from ..providers import ProviderError
from ..providers.translate import TranslateJob, Translator, create_translator
from ..resolve import Resolved, resolve
from . import RunContext, shorten

CONTEXT_REQUEST_TIMEOUT = 60
CONTEXT_UPDATE_TIMEOUT = 120
CONTEXT_ATTEMPTS = 2
CONTEXT_PROGRESS_INTERVAL = 5
CONTEXT_LOG_INTERVAL = 15


def translate_resolved(ctx: RunContext, doc: VideoDoc | None = None) -> Resolved:
    resolved = resolve(ctx.settings, "translate", ctx.project, doc)
    if resolved.profile is None:
        raise ProviderError("Chưa cấu hình provider dịch (trang Providers).")
    return resolved


def translate_profile(ctx: RunContext, doc: VideoDoc | None = None) -> ProviderProfile:
    return translate_resolved(ctx, doc).profile


def make_translator(ctx: RunContext, doc: VideoDoc | None = None) -> Translator:
    resolved = translate_resolved(ctx, doc)
    return create_translator(resolved.profile, resolved.value)


def translate_segments(
    ctx: RunContext,
    doc: VideoDoc,
    segments: list[Segment],
    targets: list[Segment],
    save=None,
    completed_ids: set[int] | None = None,
) -> int:
    """Dịch danh sách `targets` (thuộc `segments`). Trả về số câu đã dịch."""
    if not targets:
        return 0
    translator = make_translator(ctx, doc)
    context = context_before_video(ctx.store.load_context(), doc.id, [v.id for v in ctx.project.videos])
    job = TranslateJob(
        source_lang=doc.source_language or ctx.project.source_language,
        target_lang=ctx.project.target_language,
        glossary=glossary_pairs(context),
        log=ctx.log,
        stop_event=ctx.stop_event,
    )
    batch_size = max(1, min(ctx.settings.translate_batch_size, translator.max_batch))
    index_of = {id(seg): i for i, seg in enumerate(segments)}
    done = 0
    ctx.log(f"Dịch {len(targets)} câu bằng {translator.profile.name} ({translator.model or translator.profile.kind})")
    ctx.log(f"Tối đa {batch_size} câu/lần dịch.")
    if translator.profile.kind == "openai" and translator.thinking_mode():
        ctx.log("Thinking khi dịch phụ đề: " + dict(THINKING_OPTIONS)[translator.thinking_mode()])
    batches: list[list[Segment]] = []
    for seg in targets:
        if not batches or len(batches[-1]) >= batch_size or index_of[id(seg)] != index_of[id(batches[-1][-1])] + 1:
            batches.append([])
        batches[-1].append(seg)
    for batch in batches:
        ctx.check_stop()
        first = index_of.get(id(batch[0]), 0)
        last = index_of[id(batch[-1])]
        job.previous = [
            (s.source, s.text) for s in segments[max(0, first - 6):first] if s.text and s.source
        ]
        job.following = [s.source for s in segments[last + 1:last + 4] if s.source]
        job.speakers = [s.speaker for s in batch]
        if translator.uses_context:
            job.context_text = context_block(
                context, ctx.project.instructions,
                texts=[s.source for s in segments[max(0, first - 6):last + 4]], speakers=job.speakers,
            )
        job.durations = [s.duration for s in batch]
        results = translator.translate([s.source for s in batch], job)
        if len(results) != len(batch) or any(not isinstance(text, str) or not text.strip() for text in results):
            raise ProviderError("Bản dịch thiếu câu hoặc có câu rỗng; đã giữ nguyên dữ liệu trước lượt dịch này.")
        for seg, text in zip(batch, results):
            seg.text = text.strip()
        done += len(batch)
        ctx.progress(done * 100.0 / len(targets), f"Đã dịch {done}/{len(targets)} câu")
        if save:
            save()
        if completed_ids is not None:
            completed_ids.update(seg.id for seg in batch)
    return done


def run_translate(
    ctx: RunContext, doc: VideoDoc, segments: list[Segment], only_missing: bool = True, save=None,
    completed_ids: set[int] | None = None,
) -> None:
    targets = [
        s for s in segments
        if s.source.strip() and not s.locked and (not only_missing or not s.text.strip())
        and (completed_ids is None or s.id not in completed_ids)
    ]
    if not targets:
        ctx.log("Không có câu nào cần dịch.")
    translate_segments(ctx, doc, segments, targets, save, completed_ids)


def context_llm(ctx: RunContext, doc: VideoDoc | None = None) -> Translator | None:
    if ctx.project.context_profile:
        profile = ctx.settings.find_translate(ctx.project.context_profile)
        if profile is not None and profile.is_llm:
            return create_translator(profile)
    resolved = translate_resolved(ctx, doc)
    if not resolved.profile.is_llm:
        return None
    return create_translator(resolved.profile, resolved.value)


def update_context(ctx: RunContext, doc: VideoDoc, segments: list[Segment], *, force: bool = False) -> list[str]:
    ctx.check_stop()
    base = ctx.store.load_context()
    source_lang = doc.source_language or ctx.project.source_language
    fingerprint = context_fingerprint(segments, source_lang, ctx.project.target_language)
    parent = parent_fingerprint(base, doc.id, [v.id for v in ctx.project.videos])
    record = next((ep for ep in base.episodes if ep.video_id == doc.id), None)
    if not force and record and record.parent_fingerprint == parent:
        if record.fingerprint == fingerprint or record.fingerprint == context_fingerprint(
                shorten.context_inputs(segments), source_lang, ctx.project.target_language):
            ctx.log("Ngữ cảnh của video không đổi; dùng phiên bản đã lưu.")
            ctx.progress(100, "Ngữ cảnh đã cập nhật, không có nội dung mới")
            return []
    llm = context_llm(ctx, doc)
    if llm is None:
        ctx.log("Bỏ qua cập nhật ngữ cảnh: cần một provider LLM (OpenAI/Gemini/Anthropic).")
        return []
    ctx.progress(0, "Cập nhật ngữ cảnh project")
    before = context_before_video(base, doc.id, [v.id for v in ctx.project.videos])
    staged = clone(before)
    windows = shorten.predict(ctx, doc, segments, before)
    suggestions = {}
    changes: list[str] = []
    chunks = [segments[i:i + 600] for i in range(0, len(segments), 600)] or [[]]
    for index, chunk in enumerate(chunks):
        ctx.check_stop()
        prompt = build_update_prompt(staged, chunk, source_lang, ctx.project.target_language, doc.name)
        requested = {s.id: windows[s.id] for s in chunk if s.id in windows} if windows else {}
        if requested:
            prompt += shorten.prompt_suffix(requested)
        if base.summary and not base.core_summary:
            prompt += (
                "\n\nLEGACY SERIES MEMORY (may contain later episodes):\n" + base.summary
                + "\nPreserve supported enduring facts in core_summary, without assuming later events occur in this episode. "
                "Do not complete a truncated name by guessing. Recent summary must follow this episode's position."
            )
        raw = _complete_context(ctx, llm, prompt)
        for attempt in range(2):
            try:
                data = validate_update(extract_json(raw))
                if chunk and not data.get("summary", "").strip():
                    raise ValueError("summary phải chứa tóm tắt hoàn chỉnh của phần nội dung đang cập nhật.")
                break
            except (ValueError, TypeError) as exc:
                if attempt:
                    raise ProviderError(f"Kết quả ngữ cảnh không hợp lệ: {exc}. Giữ ngữ cảnh cũ.") from exc
                ctx.log("Yêu cầu API trả lại ngữ cảnh đúng cấu trúc và độ dài, không cắt câu.")
                raw = _complete_context(ctx, llm, prompt + "\n\nRepair your previous response. "
                    + str(exc) + " Return the complete corrected JSON. Shorten summaries by rewriting complete sentences, never by cutting characters.\nPREVIOUS RESPONSE:\n" + raw)
        changes.extend(merge_update(staged, data, doc.name, segments=chunk))
        if requested:
            suggestions.update(shorten.alternatives(data, requested))
        ctx.progress((index + 1) * 90 / len(chunks), f"Đã đọc ngữ cảnh {index + 1}/{len(chunks)} phần")
    ctx.check_stop()
    episode = ContextEpisode(doc.id, doc.name, fingerprint, before.summary, before.core_summary, staged.summary, staged.core_summary, parent)

    def commit(latest):
        ctx.check_stop()
        combined = merge_context_edits(latest, base, staged, manual=False)
        video_ids = [v.id for v in ctx.store.load_project().videos]
        position = video_ids.index(doc.id) if doc.id in video_ids else -1
        if position < summary_position(latest, video_ids):
            combined.summary = latest.summary
            combined.core_summary = latest.core_summary or staged.core_summary
        else:
            combined.summary_video_id = doc.id
        combined.episodes = [ep for ep in latest.episodes if ep.video_id != doc.id] + [episode]
        if doc.id not in combined.processed_videos:
            combined.processed_videos.append(doc.id)
        return combined

    committed = ctx.store.update_context(commit)
    if ctx.project.auto_shorten and doc.tracks.dub:
        shorten.remember(segments, suggestions, committed, ctx.project.target_language)
    ctx.context_changed()
    ctx.log("Ngữ cảnh: " + ("; ".join(changes) if changes else "không có thay đổi"))
    ctx.progress(100, "Đã cập nhật ngữ cảnh")
    return changes


def _complete_context(ctx: RunContext, llm: Translator, prompt: str) -> str:
    """Chờ API có tiến độ, cho dừng ngay và giới hạn tổng thời gian cập nhật."""
    llm.request_timeout = CONTEXT_REQUEST_TIMEOUT
    llm.purpose = "context"
    request_stop = threading.Event()
    finished = threading.Event()
    response: list[str] = []
    errors: list[Exception] = []
    job = TranslateJob(
        log=lambda message: ctx.log(message) if not request_stop.is_set() else None,
        stop_event=request_stop,
    )

    def request() -> None:
        # Chỉ gọi API ở luồng này. Kết quả về muộn không được tự ghi ngữ cảnh.
        try:
            response.append(llm.complete(UPDATE_SYSTEM, prompt, job=job, attempts=CONTEXT_ATTEMPTS))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            finished.set()

    ctx.log(
        f"Cập nhật ngữ cảnh bằng {llm.profile.name} ({llm.model or llm.profile.kind}): "
        f"timeout {CONTEXT_REQUEST_TIMEOUT}s/lần, tối đa {CONTEXT_ATTEMPTS} lần; "
        f"giới hạn tổng {CONTEXT_UPDATE_TIMEOUT}s."
    )
    if llm.profile.kind == "openai" and llm.thinking_mode():
        ctx.log("Thinking khi cập nhật ngữ cảnh: " + dict(THINKING_OPTIONS)[llm.thinking_mode()])
    started = time.monotonic()
    next_progress = CONTEXT_PROGRESS_INTERVAL
    next_log = CONTEXT_LOG_INTERVAL
    threading.Thread(target=request, name="context-api", daemon=True).start()
    try:
        while not finished.wait(min(0.25, max(0.001, CONTEXT_UPDATE_TIMEOUT))):
            ctx.check_stop()
            elapsed = time.monotonic() - started
            if elapsed >= CONTEXT_UPDATE_TIMEOUT:
                raise ProviderError(f"Cập nhật ngữ cảnh quá {CONTEXT_UPDATE_TIMEOUT}s chờ API.")
            message = f"Đang cập nhật ngữ cảnh: chờ API {elapsed:.0f}s/{CONTEXT_UPDATE_TIMEOUT}s"
            if elapsed >= next_progress:
                ctx.progress(0, message)
                next_progress += CONTEXT_PROGRESS_INTERVAL
            if elapsed >= next_log:
                ctx.log(message)
                next_log += CONTEXT_LOG_INTERVAL
        ctx.check_stop()
        if time.monotonic() - started >= CONTEXT_UPDATE_TIMEOUT:
            raise ProviderError(f"Cập nhật ngữ cảnh quá {CONTEXT_UPDATE_TIMEOUT}s chờ API.")
        if errors:
            raise errors[0]
        return response[0]
    finally:
        request_stop.set()
