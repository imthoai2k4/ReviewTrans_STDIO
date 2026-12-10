from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field, replace
from typing import Callable

from ...context import extract_json
from ...langs import english_name
from ...proc import StopRequested, call_interruptibly
from .. import KeyRing, ProviderError
from ...config import MAX_TRANSLATE_BATCH_SIZE, ProviderProfile
from .rate_limit import is_daily_quota, is_rate_limit, request_gate, request_interval, retry_after


@dataclass
class TranslateJob:
    source_lang: str = "auto"
    target_lang: str = "vi"
    context_text: str = ""
    glossary: list[tuple[str, str]] = field(default_factory=list)
    previous: list[tuple[str, str]] = field(default_factory=list)  # (gốc, đã dịch) ngay trước batch
    durations: list[float] = field(default_factory=list)  # thời lượng lời nói đã căn, cùng thứ tự lines
    speakers: list[str] = field(default_factory=list)
    following: list[str] = field(default_factory=list)
    log: Callable[[str], None] | None = None
    stop_event: threading.Event | None = None

    def check_stop(self) -> None:
        if self.stop_event is not None and self.stop_event.is_set():
            raise StopRequested()

    def emit(self, message: str) -> None:
        if self.log:
            self.log(message)


class IncompleteTranslation(ProviderError):
    """API dừng vì hết dung lượng đầu ra; không lưu hoặc dùng phản hồi dở dang."""


class Translator:
    uses_context = False
    default_model = ""
    max_batch = 100
    request_timeout: float = 300

    def __init__(self, profile: ProviderProfile, model_override: str = "") -> None:
        self.profile = profile
        self.model = model_override or profile.model or self.default_model
        self.keys = KeyRing(profile.api_keys)
        self.purpose = "subtitle"

    def thinking_mode(self) -> str:
        mode = self.profile.option(f"{self.purpose}_thinking", "")
        return mode if mode in ("enabled", "disabled", "low", "medium", "high") else ""

    def translate(self, lines: list[str], job: TranslateJob) -> list[str]:
        raise NotImplementedError

    def complete(
        self, system: str, prompt: str, job: TranslateJob | None = None, attempts: int | None = None,
    ) -> str:
        raise ProviderError(f"{self.profile.name} không hỗ trợ sinh văn bản tự do (cần LLM).")

    def list_models(self) -> list[str]:
        """Danh sách model mà API cho phép (máy dịch không có model → rỗng)."""
        return []

    def test(self) -> str:
        result = self.translate(["你好，世界"], TranslateJob(source_lang="zh", target_lang="vi"))
        return result[0]


RULES = (
    "You are a professional subtitle translator for movie-recap / review videos that will be dubbed.\n"
    "CONSTRAINTS:\n"
    "- The translation is read aloud by TTS, so it must be concise and match the spoken duration of "
    "the original line as closely as possible. Accuracy and complete meaning take priority over brevity; never truncate words or facts to fit the duration.\n"
    "- If the source line is short, prefer a concise translation without omitting meaning or "
    "breaking a complete word, name or expression. Never enforce a character count by cutting text.\n"
    "- Each duration_seconds is the available spoken time, not a request to add words. "
    "Choose concise phrasing that can be spoken in that time without losing the meaning.\n"
    "- Interpret each item using the surrounding context, while keeping its own content in its own id "
    "and preserving the same number of items with the same ids. "
    "Never merge, split, skip, reorder or add items.\n"
    "- Keep the complete translation of each source item in that same id. Never transfer a word, "
    "syllable, name or clause to the preceding/following item to balance length. "
    "Read neighbouring lines for meaning, but do not translate them into this item's output.\n"
    "- Keep names, titles and forms of address consistent with the context below.\n"
    "- Output natural spoken {target} with correct pronouns for the relationship between speakers.\n"
    "- Use speaker metadata only when provided; when identity or addressee is uncertain, use neutral wording without inventing relationships.\n"
    "- Do not add notes, romanisation or quotes that are not in the source."
)


class LLMTranslator(Translator):
    uses_context = True
    max_batch = MAX_TRANSLATE_BATCH_SIZE

    def __init__(self, profile: ProviderProfile, model_override: str = "") -> None:
        super().__init__(profile, model_override)
        self._gate = request_gate(profile, self.model)
        self._request_context = threading.local()

    @property
    def request_interval(self) -> float:
        return request_interval(self.profile)

    def _wait_for_request(self) -> None:
        # Job gắn với luồng đang gọi API, bao gồm nhánh fallback của provider.
        self._gate.wait(self.request_interval, getattr(self._request_context, "job", None))

    def _call(self, system: str, prompt: str, key: str) -> str:
        raise NotImplementedError

    def complete(
        self, system: str, prompt: str, job: TranslateJob | None = None, attempts: int | None = None,
    ) -> str:
        return self._with_retry(
            lambda key: self._call(system, prompt, key),
            attempts=3 if attempts is None else max(1, attempts), job=job,
        )

    def _with_retry(self, func, attempts: int = 3, job: TranslateJob | None = None):
        attempts = max(1, min(3, attempts))
        last_error: Exception | None = None
        for attempt in range(attempts):
            if job:
                job.check_stop()
            key = self.keys.next()

            def request():
                self._request_context.job = job
                try:
                    self._wait_for_request()
                    if job:
                        job.check_stop()
                    return func(key)
                finally:
                    self._request_context.job = None

            try:
                result = call_interruptibly(request, job.stop_event if job else None)
                if job:
                    job.check_stop()
                return result
            except StopRequested:
                raise
            except IncompleteTranslation:
                raise
            except Exception as exc:  # noqa: BLE001 - SDK khác nhau ném lỗi khác nhau
                if job:
                    job.check_stop()
                last_error = exc
                if is_daily_quota(exc):
                    raise ProviderError(
                        f"{self.profile.name}: Đã hết hạn mức dịch trong ngày. "
                        "Chờ hạn mức được đặt lại hoặc chọn provider/model "
                        "có hạn mức khả dụng trong API và cấu hình video. "
                        "Chạy lại ngay không giải quyết được lỗi này; các câu đã dịch vẫn được lưu."
                    ) from exc
                retry = attempt + 1 < attempts and not (_is_fatal(exc) and len(self.keys) <= 1)
                limited = is_rate_limit(exc)
                backoff = min(60, 5 * 2 ** attempt) if limited else min(20, 2 ** attempt)
                delay = max(self.request_interval, retry_after(exc), backoff)
                # Giữ cooldown cả sau lần thử cuối để bấm chạy lại không gửi ngay.
                self._gate.defer(delay)
                if job:
                    action = f"thử lại sau ít nhất {delay:g}s (lần {attempt + 2}/{attempts})" if retry else "dừng thử"
                    job.emit(f"  lỗi {type(exc).__name__}: {str(exc)[:300]} — {action}")
                if not retry:
                    break
        if last_error is not None and is_rate_limit(last_error):
            raise ProviderError(
                f"{self.profile.name}: API vẫn đang giới hạn tần suất (429) sau {attempts} lần thử. "
                "Đã dừng; hãy chờ hạn mức hồi phục hoặc tăng khoảng cách gọi API. "
                f"Chi tiết: {str(last_error)[:300]}"
            ) from last_error
        raise ProviderError(f"{self.profile.name}: {last_error}") from last_error

    def build_prompts(self, lines: list[str], job: TranslateJob) -> tuple[str, str]:
        target = english_name(job.target_lang)
        system = RULES.format(target=target)
        if job.context_text:
            system += "\n\nPROJECT CONTEXT:\n" + job.context_text
        system += (
            "\n\nAPPLICATION OUTPUT CONTRACT (always applies, including when project style asks for plain translation):\n"
            "Return a JSON array of objects with exactly the requested ids and string text values. "
            "Only the text values contain the target-language translation. No prose outside JSON, no omitted or duplicate ids, "
            "no source-language repeats or commentary. Never truncate text or move content between ids."
        )
        items = [{"id": i + 1, "text": text} for i, text in enumerate(lines)]
        for item, speaker in zip(items, job.speakers):
            if speaker.strip():
                item["speaker"] = speaker
        for item, seconds in zip(items, job.durations):
            if seconds > 0:
                item["duration_seconds"] = round(seconds, 3)
        prompt = f"Translate from {english_name(job.source_lang)} to {target}.\n"
        if job.previous:
            prompt += "Previous lines for continuity (already translated, do NOT output them):\n"
            prompt += "\n".join(f"{src} => {dst}" for src, dst in job.previous) + "\n\n"
        if job.following:
            prompt += "Following source lines for context only (do NOT output or borrow their content):\n"
            prompt += json.dumps(job.following, ensure_ascii=False) + "\n\n"
        prompt += (
            "Items (JSON):\n"
            + json.dumps(items, ensure_ascii=False)
            + '\n\nReturn ONLY a JSON array like [{"id": 1, "text": "..."}] with exactly '
            f"{len(items)} items and the same ids."
        )
        return system, prompt

    def translate(self, lines: list[str], job: TranslateJob) -> list[str]:
        if not lines:
            return []
        system, prompt = self.build_prompts(lines, job)
        for attempt in range(2):
            try:
                raw = self._with_retry(lambda key: self._call(system, prompt, key), job=job)
            except IncompleteTranslation:
                break
            result = parse_items(raw, len(lines), strict=True)
            if result is not None:
                return result
            job.emit(f"  kết quả không khớp số dòng ({len(lines)}), thử lại…")
        if len(lines) <= 3:
            out = []
            for index, line in enumerate(lines):
                single_job = replace(
                    job, durations=job.durations[index:index + 1], speakers=job.speakers[index:index + 1],
                    previous=(job.previous + list(zip(lines[:index], out)))[-6:],
                    following=(lines[index + 1:] + job.following)[:3],
                )
                single = self._with_retry(
                    lambda key, l=line: self._call(*self.build_prompts([l], single_job), key), job=job
                )
                parsed = parse_items(single, 1, strict=True)
                if parsed is None:
                    raise ProviderError("API trả bản dịch thiếu/sai ID câu hoặc JSON không hoàn chỉnh; không lưu phản hồi dở dang.")
                out.append(parsed[0])
            return out
        middle = len(lines) // 2
        job.emit(f"  chia nhỏ batch {len(lines)} → {middle} + {len(lines) - middle}")
        left = self.translate(lines[:middle], replace(
            job, durations=job.durations[:middle], speakers=job.speakers[:middle], following=(lines[middle:] + job.following)[:3],
        ))
        right = self.translate(lines[middle:], replace(
            job, durations=job.durations[middle:], speakers=job.speakers[middle:],
            previous=(job.previous + list(zip(lines[:middle], left)))[-6:],
        ))
        return left + right


def parse_items(raw: str, expected: int, *, strict: bool = False) -> list[str] | None:
    try:
        data = extract_json(raw)
    except (ValueError, TypeError):
        data = None
    if isinstance(data, dict):
        for key in ("items", "translations", "result", "data"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
        else:
            if all(str(k).isdigit() for k in data.keys()):
                data = [{"id": int(k), "text": v} for k, v in data.items()]
    if isinstance(data, list):
        mapping: dict[int, str] = {}
        for position, item in enumerate(data, start=1):
            if strict and (not isinstance(item, dict) or "id" not in item):
                return None
            if isinstance(item, dict):
                ident = item.get("id", position)
                text = item.get("text", item.get("t", item.get("translation", "")))
            else:
                ident, text = position, item
            try:
                ident = int(ident) if type(ident) is int or (isinstance(ident, str) and ident.isdigit()) else None
                if ident is None or (strict and (ident in mapping or ident < 1 or ident > expected or not isinstance(text, str) or not text.strip())):
                    return None
                mapping[ident] = str(text).strip()
            except (TypeError, ValueError):
                continue
        if all(i in mapping for i in range(1, expected + 1)) and (not strict or len(data) == expected):
            return [mapping[i] for i in range(1, expected + 1)]
        return None
    if strict:
        return None
    lines = [line.strip() for line in raw.strip().splitlines() if line.strip()]
    if len(lines) == expected:
        return lines
    return None


def _is_fatal(exc: Exception) -> bool:
    text = str(exc).lower()
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if status in (400, 401, 403, 404):
        return "rate" not in text and "quota" not in text
    return False
