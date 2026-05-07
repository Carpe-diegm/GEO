"""
market_phase.py — stamps a market phase tag at record write time.

Storage rule:
  - All timestamps stored in UTC (TIMESTAMPTZ).
  - market_phase is derived from the IST wall-clock at the moment of the event
    and persisted so time-bucket analysis never requires timezone reconstruction.

IST = UTC + 5:30
"""
from datetime import datetime, timezone, timedelta, date
from enum import Enum


IST_OFFSET = timedelta(hours=5, minutes=30)


class MarketPhase(str, Enum):
    OPEN   = "OPEN"     # 09:15 – 09:30 IST  (auction spillover, widest spreads)
    NORMAL = "NORMAL"   # 09:30 – 12:00 IST & 13:00 – 15:00 IST
    MIDDAY = "MIDDAY"   # 12:00 – 13:00 IST  (thin order books)
    CLOSE  = "CLOSE"    # 15:00 – 15:30 IST  (pre-close acceleration)
    AFTER  = "AFTER"    # outside market hours


def get_market_phase(utc_dt: datetime | None = None) -> str:
    """
    Derive the market phase from a UTC datetime.
    Defaults to now() if no datetime is supplied.

    Returns the MarketPhase string value so it can be stored directly
    in a VARCHAR/TEXT column without enum complexity in the DB.
    """
    if utc_dt is None:
        utc_dt = datetime.now(timezone.utc)

    # Ensure timezone-aware
    if utc_dt.tzinfo is None:
        utc_dt = utc_dt.replace(tzinfo=timezone.utc)

    ist_dt = utc_dt + IST_OFFSET

    # Express as fractional hour for easy range comparison
    t = ist_dt.hour + ist_dt.minute / 60.0 + ist_dt.second / 3600.0

    # NSE Cash Session (IST): 09:15:00 to 15:30:00
    if t < 9.25 or t >= 15.50:
        return MarketPhase.AFTER
    
    if 9.25 <= t < 9.50:
        return MarketPhase.OPEN
    
    if 12.00 <= t < 13.00:
        return MarketPhase.MIDDAY
    
    if 15.00 <= t < 15.50:
        return MarketPhase.CLOSE
    
    return MarketPhase.NORMAL


def get_execution_policy(phase: str) -> str:
    """
    Returns the execution policy for a given market phase.
    OPEN phase is marked as OBSERVE_ONLY to prevent microstructure distortion
    from affecting live promotion qualification.
    """
    if phase == MarketPhase.OPEN:
        return "OBSERVE_ONLY"
    return "ACTIVE"


def get_session_date(utc_dt: datetime | None = None) -> date:
    """
    Returns the IST trading date for the given UTC datetime.
    """
    if utc_dt is None:
        utc_dt = datetime.now(timezone.utc)

    if utc_dt.tzinfo is None:
        utc_dt = utc_dt.replace(tzinfo=timezone.utc)

    ist_dt = utc_dt + IST_OFFSET
    return ist_dt.date()
