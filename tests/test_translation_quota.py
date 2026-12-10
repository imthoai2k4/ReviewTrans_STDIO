from unittest.mock import Mock

import pytest

from reviewtrans.core.config import ProviderProfile
from reviewtrans.core.providers import ProviderError
from reviewtrans.core.providers.translate.base import LLMTranslator, TranslateJob

pytestmark = pytest.mark.usefixtures("translation_clock")


def test_daily_free_quota_stops_without_repeating_requests(translation_clock):
    translator = LLMTranslator(ProviderProfile(name="API dịch", api_keys=["one", "two"]))
    call = Mock(side_effect=RuntimeError("Error code: 429 - Rate limit exceeded: free-models-per-day"))
    with pytest.raises(ProviderError, match="Đã hết hạn mức"):
        translator._with_retry(call, job=TranslateJob())
    call.assert_called_once()
    assert translation_clock.sleeps == []


def test_temporary_rate_limit_can_still_recover(translation_clock):
    translator = LLMTranslator(ProviderProfile())
    call = Mock(side_effect=[RuntimeError("429 Provider temporarily rate limited"), "ok"])
    assert translator._with_retry(call) == "ok"
    assert call.call_count == 2
    assert translation_clock.sleeps == [5.0]
