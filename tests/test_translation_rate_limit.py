from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from reviewtrans.core.config import ProviderProfile, SettingsStore, TRANSLATE_KINDS
from reviewtrans.core.models import clone
from reviewtrans.core.proc import StopRequested
from reviewtrans.core.providers import ProviderError
from reviewtrans.core.providers.translate.base import LLMTranslator, TranslateJob
from reviewtrans.core.providers.translate.rate_limit import request_interval, retry_after


def test_spacing_uses_start_times_and_counts_time_spent_in_api(translation_clock):
    translator = LLMTranslator(ProviderProfile())
    starts = []

    def request(_key):
        starts.append(translation_clock.now)
        return "ok"

    translator._with_retry(request)
    translation_clock.now += 1
    translator._with_retry(request)
    translation_clock.now += 7
    translator._with_retry(request)
    assert starts == [100, 105, 112]
    assert translation_clock.sleeps == [4]


@pytest.mark.parametrize("value, expected", [(0, 0), (2.5, 2.5), (-1, 0), (99, 60), ("bad", 5), ("nan", 5), ("inf", 5)])
def test_interval_values_are_bounded_and_invalid_values_use_default(value, expected):
    assert request_interval(ProviderProfile(options={"request_interval": value})) == expected


def test_same_profile_model_shares_schedule_across_translators_and_keys(translation_clock):
    profile = ProviderProfile(kind="gemini", model="model", api_keys=["one", "two"])
    first = LLMTranslator(profile)
    snapshot = clone(profile)
    snapshot.api_keys = ["other-key"]
    second = LLMTranslator(snapshot, "models/model")
    starts = []
    request = lambda _key: starts.append(translation_clock.now)
    first._with_retry(request)
    second._call = lambda _system, _prompt, key: request(key)
    second.complete("system", "prompt")
    # Cập nhật ngữ cảnh cùng model và profile cũng phải chờ.
    second.purpose = "context"
    second.complete("system", "prompt")
    # Model khác và profile khác có lịch riêng.
    LLMTranslator(profile, "other-model")._with_retry(request)
    LLMTranslator(ProviderProfile(model="model"))._with_retry(request)
    assert starts == [100, 105, 110, 110, 110]


def test_default_spacing_keeps_every_rolling_minute_below_15_requests(translation_clock):
    translator = LLMTranslator(ProviderProfile())
    starts = []
    for _ in range(40):
        translator._with_retry(lambda _key: starts.append(translation_clock.now))
    assert max(sum(start <= other <= start + 60 for other in starts) for start in starts) <= 13


def test_rate_limit_stops_after_three_attempts_even_with_many_keys_and_keeps_cooldown(translation_clock):
    profile = ProviderProfile(api_keys=[f"key-{i}" for i in range(10)])
    translator = LLMTranslator(profile)
    starts = []

    def limited(_key):
        starts.append(translation_clock.now)
        raise RuntimeError("429 RESOURCE_EXHAUSTED")

    with pytest.raises(ProviderError, match="sau 3 lần thử"):
        translator._with_retry(limited, attempts=10)
    assert starts == [100, 105, 115]
    recovered = LLMTranslator(clone(profile))
    recovered._with_retry(lambda _key: starts.append(translation_clock.now))
    assert starts == [100, 105, 115, 135]


def test_server_retry_hint_applies_even_when_regular_spacing_is_disabled(translation_clock):
    translator = LLMTranslator(ProviderProfile(options={"request_interval": 0}))
    error = RuntimeError("429")
    error.response = SimpleNamespace(headers={"Retry-After": "45"})
    call = Mock(side_effect=[error, "ok"])
    assert translator._with_retry(call) == "ok"
    assert translation_clock.sleeps == [45]


def test_gemini_retry_info_and_daily_quota(translation_clock):
    from google.genai.errors import ClientError

    temporary = ClientError(429, {"error": {"details": [
        {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "32.5s"},
    ]}})
    translator = LLMTranslator(ProviderProfile(kind="gemini"))
    assert translator._with_retry(Mock(side_effect=[temporary, "ok"])) == "ok"
    assert translation_clock.sleeps == [32.5]

    daily = ClientError(429, {"error": {"details": [{"violations": [
        {"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"},
    ]}]}})
    call = Mock(side_effect=daily)
    with pytest.raises(ProviderError, match="trong ngày"):
        LLMTranslator(ProviderProfile(kind="gemini"))._with_retry(call)
    call.assert_called_once()


def test_retry_after_http_date_and_invalid_headers():
    error = RuntimeError("429")
    error.response = SimpleNamespace(headers={
        "Retry-After": format_datetime(datetime.now(timezone.utc) + timedelta(seconds=40), usegmt=True),
    })
    assert 38 < retry_after(error) <= 40
    error.response.headers["Retry-After"] = "not a date"
    assert retry_after(error) == 0
    error.details = {"retryDelay": {"seconds": "12", "nanos": 500_000_000}}
    assert retry_after(error) == 12.5


def test_invalid_output_retry_and_split_batches_obey_spacing(translation_clock):
    class Translator(LLMTranslator):
        def _call(self, system, prompt, key):
            starts.append(translation_clock.now)
            # Hai lần sai định dạng cho 4 câu, sau đó chia thành 2 + 2.
            if len(starts) <= 2:
                return "[]"
            return json.dumps([{"id": 1, "text": "A"}, {"id": 2, "text": "B"}])

    starts = []
    translator = Translator(ProviderProfile())
    assert translator.translate(["a", "b", "c", "d"], TranslateJob()) == ["A", "B", "A", "B"]
    assert starts == [100, 105, 110, 115]


def test_stop_during_spacing_does_not_send_request_or_reset_shared_schedule():
    profile = ProviderProfile()
    translator = LLMTranslator(profile)
    translator._with_retry(lambda _key: "ok")
    stop = threading.Event()
    call = Mock(return_value="unexpected")
    # Dừng khi log báo đang chờ, không cần chờ 5 giây thật.
    job = TranslateJob(stop_event=stop, log=lambda _message: stop.set())
    started = time.monotonic()
    with pytest.raises(StopRequested):
        LLMTranslator(clone(profile))._with_retry(call, job=job)
    assert time.monotonic() - started < 1
    call.assert_not_called()


def test_concurrent_translators_do_not_burst_requests():
    profile = ProviderProfile(options={"request_interval": 0.04})
    starts = []
    lock = threading.Lock()

    def run(_index):
        def request(_key):
            with lock:
                starts.append(time.monotonic())
        LLMTranslator(clone(profile))._with_retry(request)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(run, range(6)))
    assert len(starts) == 6
    assert all(b - a >= 0.035 for a, b in zip(starts, starts[1:]))


@pytest.mark.parametrize("kind", ["openai", "gemini", "anthropic"])
def test_interval_ui_defaults_saves_and_restores_per_profile(qapp, tmp_path, kind):
    from reviewtrans.ui.pages.providers import ProfileEditor

    store = SettingsStore(tmp_path / "settings.json")
    profile = ProviderProfile(kind=kind)
    store.settings.translate_profiles = [profile]
    editor = ProfileEditor(TRANSLATE_KINDS)
    try:
        editor.set_profile(profile)
        assert editor.request_interval.value() == 5
        editor.request_interval.setValue(4.5)
        store.save()
        loaded = SettingsStore(store.path).settings.translate_profiles[0]
        editor.set_profile(loaded)
        assert editor.request_interval.value() == 4.5
        editor.request_interval.setValue(0)
        assert loaded.options["request_interval"] == 0
        editor.set_profile(ProviderProfile(kind="vbee"))
        assert editor.request_interval is None
    finally:
        editor.close()
        editor.deleteLater()


def test_gemini_disables_sdk_retries(monkeypatch, translation_clock):
    from google import genai
    from reviewtrans.core.providers.translate.llm import GeminiCompatTranslator

    client = Mock()
    client.models.generate_content.return_value = SimpleNamespace(text="ok")
    factory = Mock(return_value=client)
    monkeypatch.setattr(genai, "Client", factory)
    translator = GeminiCompatTranslator(ProviderProfile(kind="gemini", api_keys=["test-key"]))
    assert translator.complete("system", "prompt") == "ok"
    assert factory.call_args.kwargs["http_options"].retry_options.attempts == 1
    client.models.generate_content.assert_called_once()
