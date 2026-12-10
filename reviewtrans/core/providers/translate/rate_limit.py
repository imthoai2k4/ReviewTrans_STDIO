"""Điều tiết request dùng chung giữa các translator của cùng profile/model."""
from __future__ import annotations

import math
import re
import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

from ...config import DEFAULT_TRANSLATE_REQUEST_INTERVAL, MAX_TRANSLATE_REQUEST_INTERVAL, ProviderProfile
from ...proc import StopRequested


def request_interval(profile: ProviderProfile) -> float:
    try:
        value = float(profile.option("request_interval", DEFAULT_TRANSLATE_REQUEST_INTERVAL))
    except (TypeError, ValueError):
        return DEFAULT_TRANSLATE_REQUEST_INTERVAL
    if not math.isfinite(value):
        return DEFAULT_TRANSLATE_REQUEST_INTERVAL
    return min(MAX_TRANSLATE_REQUEST_INTERVAL, max(0.0, value))


class RequestGate:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last_start: float | None = None
        self._blocked_until = 0.0

    def wait(self, interval: float, job=None) -> None:
        announced = False
        while True:
            if job:
                job.check_stop()
            with self._lock:
                now = time.monotonic()
                due = self._blocked_until
                if self._last_start is not None:
                    due = max(due, self._last_start + interval)
                delay = due - now
                if delay <= 0:
                    self._last_start = now
                    return
            if job and not announced:
                job.emit(f"  Chờ {delay:.1f}s trước khi gọi API (giãn request / chờ hạn mức).")
                announced = True
            # Chờ ngoài lock; mọi luồng kiểm tra lại lịch trước khi được gửi.
            _wait(min(delay, 60.0), job)

    def defer(self, seconds: float) -> None:
        with self._lock:
            self._blocked_until = max(self._blocked_until, time.monotonic() + seconds)


def _wait(seconds: float, job=None) -> None:
    if job and job.stop_event is not None:
        if job.stop_event.wait(seconds):
            raise StopRequested()
    else:
        time.sleep(seconds)


_gates: dict[tuple[str, str, str, str], RequestGate] = {}
_gates_lock = threading.Lock()


def request_gate(profile: ProviderProfile, model: str) -> RequestGate:
    # Không tách theo API key: nhiều key có thể cùng dùng quota của một project.
    key = (profile.id, profile.kind, profile.base_url.rstrip("/"), model.removeprefix("models/"))
    with _gates_lock:
        return _gates.setdefault(key, RequestGate())


def is_rate_limit(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    return str(status) == "429" or bool(re.search(r"\b429\b|rate.?limit|resource_exhausted", str(exc), re.I))


def is_daily_quota(exc: Exception) -> bool:
    return bool(re.search(r"free-models-per-day|per_?day|per day|daily quota", str(exc), re.I))


def _seconds(value) -> float | None:
    try:
        if isinstance(value, dict):
            value = float(value.get("seconds", 0)) + float(value.get("nanos", 0)) / 1e9
        elif isinstance(value, str):
            value = value.removesuffix("s")
        number = float(value)
        return number if math.isfinite(number) and number >= 0 else None
    except (TypeError, ValueError, OverflowError):
        return None


def retry_after(exc: Exception) -> float:
    """Đọc Retry-After (giây hoặc HTTP date) và google.rpc.RetryInfo."""
    delays = [0.0]
    for headers in (getattr(exc, "headers", None), getattr(getattr(exc, "response", None), "headers", None)):
        if headers is None:
            continue
        value = headers.get("retry-after") or headers.get("Retry-After")
        if value is None:
            continue
        seconds = _seconds(value)
        if seconds is None:
            try:
                date = parsedate_to_datetime(value)
                if date.tzinfo is None:
                    date = date.replace(tzinfo=timezone.utc)
                seconds = max(0.0, (date - datetime.now(timezone.utc)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                continue
        delays.append(seconds)

    def collect(data) -> None:
        if isinstance(data, dict):
            for key, value in data.items():
                if key in ("retryDelay", "retry_delay"):
                    seconds = _seconds(value)
                    if seconds is not None:
                        delays.append(seconds)
                elif isinstance(value, (dict, list)):
                    collect(value)
        elif isinstance(data, list):
            for value in data:
                collect(value)

    for attr in ("details", "body", "response_json"):
        collect(getattr(exc, attr, None))
    for match in re.finditer(r"(?:retry in\s+|retryDelay['\"]?\s*:\s*['\"]?)(\d+(?:\.\d+)?)s", str(exc), re.I):
        seconds = _seconds(match.group(1))
        if seconds is not None:
            delays.append(seconds)
    return max(delays)
