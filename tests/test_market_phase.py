"""
Tests for market_phase.py
Verifies IST phase derivation from UTC timestamps.
All assertions use UTC input — IST conversion is internal to the utility.
"""
from datetime import datetime, timezone, timedelta
import pytest
from backend.app.core.utils.market_phase import get_market_phase, MarketPhase

IST = timedelta(hours=5, minutes=30)


def _utc(hour: int, minute: int = 0) -> datetime:
    """Build a UTC datetime that corresponds to IST hour:minute on an arbitrary date."""
    ist_naive = datetime(2026, 5, 4, hour, minute)
    utc = ist_naive - IST          # convert IST → UTC
    return utc.replace(tzinfo=timezone.utc)


class TestMarketPhase:

    def test_open_phase_start(self):
        # 09:15 IST
        assert get_market_phase(_utc(9, 15)) == MarketPhase.OPEN

    def test_open_phase_mid(self):
        # 09:22 IST
        assert get_market_phase(_utc(9, 22)) == MarketPhase.OPEN

    def test_open_phase_end_boundary(self):
        # 09:29 IST — still OPEN
        assert get_market_phase(_utc(9, 29)) == MarketPhase.OPEN

    def test_normal_after_open(self):
        # 09:30 IST — transitions to NORMAL
        assert get_market_phase(_utc(9, 30)) == MarketPhase.NORMAL

    def test_normal_mid_session(self):
        # 11:00 IST
        assert get_market_phase(_utc(11, 0)) == MarketPhase.NORMAL

    def test_midday_start(self):
        # 12:00 IST
        assert get_market_phase(_utc(12, 0)) == MarketPhase.MIDDAY

    def test_midday_mid(self):
        # 12:30 IST
        assert get_market_phase(_utc(12, 30)) == MarketPhase.MIDDAY

    def test_midday_end_boundary(self):
        # 12:59 IST — still MIDDAY
        assert get_market_phase(_utc(12, 59)) == MarketPhase.MIDDAY

    def test_normal_after_midday(self):
        # 13:00 IST — returns to NORMAL
        assert get_market_phase(_utc(13, 0)) == MarketPhase.NORMAL

    def test_normal_afternoon(self):
        # 14:00 IST
        assert get_market_phase(_utc(14, 0)) == MarketPhase.NORMAL

    def test_afternoon_normal(self):
        # 14:00 IST — should be NORMAL, not AFTER
        assert get_market_phase(_utc(14, 0)) == MarketPhase.NORMAL

    def test_close_phase_start(self):
        # 15:00 IST
        assert get_market_phase(_utc(15, 0)) == MarketPhase.CLOSE

    def test_close_phase_mid(self):
        # 15:15 IST
        assert get_market_phase(_utc(15, 15)) == MarketPhase.CLOSE

    def test_close_phase_end_boundary(self):
        # 15:29:59 IST — still CLOSE
        assert get_market_phase(_utc(15, 29, 59)) == MarketPhase.CLOSE

    def test_after_market_hours(self):
        # 15:30 IST — market closed
        assert get_market_phase(_utc(15, 30)) == MarketPhase.AFTER

    def test_pre_market(self):
        # 08:00 IST — before open
        assert get_market_phase(_utc(8, 0)) == MarketPhase.AFTER

    def test_defaults_to_now_without_error(self):
        # Calling without argument must not raise
        result = get_market_phase()
        assert result in list(MarketPhase)

    def test_naive_datetime_handled(self):
        # Naive datetime (no tzinfo) should be treated as UTC without error
        naive = datetime(2026, 5, 4, 3, 45)  # 09:15 IST as UTC naive
        assert get_market_phase(naive) == MarketPhase.OPEN

    def test_session_date_is_ist(self):
        # 2026-05-04 03:45 UTC is 2026-05-04 09:15 IST
        utc_morning = datetime(2026, 5, 4, 3, 45, tzinfo=timezone.utc)
        assert get_session_date(utc_morning) == date(2026, 5, 4)

        # 2026-05-03 22:00 UTC is 2026-05-04 03:30 IST
        utc_night = datetime(2026, 5, 3, 22, 0, tzinfo=timezone.utc)
        assert get_session_date(utc_night) == date(2026, 5, 4)
