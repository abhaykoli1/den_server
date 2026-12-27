import pytest

from app.billing import resolve_hourly
from app.models import TableIn


def test_extra_player_rate_is_added_for_each_player_after_the_first_two():
    rate = {
        "hourlyRate": 282,
        "extraPlayerRateEnabled": True,
        "extraPlayerRatePerMinute": 4.7,
    }

    assert resolve_hourly(rate, 2) == (282, False)
    assert resolve_hourly(rate, 3) == pytest.approx((564, False))
    assert resolve_hourly(rate, 4) == pytest.approx((846, False))


def test_extra_player_rate_can_be_disabled_and_legacy_player_rates_still_work():
    rate = {
        "hourlyRate": 282,
        "ratesByPlayers": {"3": 360},
        "extraPlayerRateEnabled": False,
        "extraPlayerRatePerMinute": 4.7,
    }

    assert resolve_hourly(rate, 3) == (360, False)


def test_extra_player_rate_is_added_to_peak_rate():
    rate = {
        "hourlyRate": 282,
        "peakHourlyRate": 348,
        "peakStartHour": 18,
        "peakEndHour": 23,
        "extraPlayerRateEnabled": True,
        "extraPlayerRatePerMinute": 1.25,
    }

    assert resolve_hourly(rate, 3, "2025-01-01T19:30:00+05:30") == (423, True)


def test_flat_table_payload_accepts_extra_player_rate_fields():
    table = TableIn.model_validate({
        "name": "Snooker",
        "billingMode": "hourly",
        "hourlyRate": 282,
        "extraPlayerRateEnabled": True,
        "extraPlayerRatePerMinute": 4.7,
    })

    assert table.rate.hourlyRate == 282
    assert table.rate.extraPlayerRateEnabled is True
    assert table.rate.extraPlayerRatePerMinute == 4.7
