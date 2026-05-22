"""
Phase 24: SectorObserverManager — generic registry replacing
hardcoded `telecom_observer` / `it_expand_observer` attributes.

All sector-specific expand/shadow logic is now configuration-driven,
not branch-driven inside the router.
"""
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, Optional, Any
from backend.app.core.portfolio.telecom_expand_observer import TelecomExpandObserver
from backend.app.core.portfolio.it_expand_observer import ITExpandObserver

# Taxonomy constants
GATING_TAXONOMY_VERSION = "gating_taxonomy_v1"
NORMALIZATION_VERSION = "normalization_v1"


class GatingReason(str, Enum):
    ELIGIBLE = "ELIGIBLE"
    OBSERVER_NOT_ELIGIBLE = "OBSERVER_NOT_ELIGIBLE"
    REGIME_BLOCKED_STRESSED = "REGIME_BLOCKED_STRESSED"
    SESSION_CLOSED_TELECOM_WINDOW = "SESSION_CLOSED_TELECOM_WINDOW"
    SESSION_CLOSED_MARKET_PHASE = "SESSION_CLOSED_MARKET_PHASE"
    UNKNOWN = "UNKNOWN"
    UNCLASSIFIED = "UNCLASSIFIED"
    INTERNAL_ERROR = "INTERNAL_ERROR"

    @property
    def category(self) -> str:
        if self == GatingReason.ELIGIBLE:
            return "PASS"
        elif self == GatingReason.OBSERVER_NOT_ELIGIBLE:
            return "OBSERVER_BLOCKED"
        elif self.name.startswith("REGIME_BLOCKED"):
            return "REGIME_BLOCKED"
        elif self.name.startswith("SESSION_CLOSED"):
            return "SESSION_CLOSED"
        elif self == GatingReason.INTERNAL_ERROR:
            return "INTERNAL_ERROR"
        else:
            return "UNKNOWN"

    def is_regime_block(self) -> bool:
        return self.category == "REGIME_BLOCKED"

    def is_session_closed(self) -> bool:
        return self.category == "SESSION_CLOSED"

    def is_unknown(self) -> bool:
        return self.category == "UNKNOWN"


def coerce_gating_reason(reason: Any) -> GatingReason:
    """
    Coerce any input reason safely into a GatingReason.
    Never raises an exception, degrading to UNKNOWN or UNCLASSIFIED when mismatched.
    """
    if isinstance(reason, GatingReason):
        return reason
    if not isinstance(reason, str):
        return GatingReason.UNCLASSIFIED

    # Try direct lookup by value
    try:
        return GatingReason(reason)
    except ValueError:
        pass

    # Try lookup by name
    try:
        return GatingReason[reason]
    except KeyError:
        pass

    if reason == "UNKNOWN":
        return GatingReason.UNKNOWN

    return GatingReason.UNCLASSIFIED


def gating_reason_category(reason: Any) -> str:
    """
    Get the category of a gating reason safely.
    """
    coerced = coerce_gating_reason(reason)
    return coerced.category


@dataclass(frozen=True)
class SectorExpansionSignal:
    """
    Frozen immutable dataclass representing a normalized execution signal contract.
    """
    sector: str
    eligible: bool
    alpha_bps: float
    meta: Dict[str, Any] = field(default_factory=dict)
    observer_name: str = "unknown"
    observer_version: str = "unknown"
    source_metrics: Dict[str, Any] = field(default_factory=dict)
    normalization_version: str = NORMALIZATION_VERSION
    gating_taxonomy_version: str = GATING_TAXONOMY_VERSION
    gating_reason: str = GatingReason.UNKNOWN.value
    policy_name: str = "unknown"
    policy_version: str = "unknown"


class SectorObserver:
    """
    Base interface for a sector shadow-expand observer.
    All concrete observers must satisfy this interface.
    """
    def evaluate_shadow_expand(self, sector: str, **kwargs) -> Dict[str, Any]:
        raise NotImplementedError


class _TelecomObserverAdapter(SectorObserver):
    """Adapts TelecomExpandObserver or stubs to the generic SectorObserver interface."""
    def __init__(self, inner=None, baseline_slippage_bps: float = 12.1):
        if inner is None:
            self._inner = TelecomExpandObserver(baseline_slippage_bps=baseline_slippage_bps)
        else:
            self._inner = inner

    def evaluate_shadow_expand(self, sector: str, **kwargs) -> Dict[str, Any]:
        if hasattr(self._inner, "evaluate_shadow_expand"):
            return self._inner.evaluate_shadow_expand(
                sector=sector,
                was_deferred=kwargs.get("was_deferred", False),
                deferred_shadow_slippage_bps=kwargs.get("deferred_shadow_slippage_bps"),
                portfolio_realized_slippage_bps=kwargs.get("portfolio_realized_slippage_bps"),
                hypothetical_slot_available=kwargs.get("hypothetical_slot_available", True),
            )
        return {
            "telecom_shadow_expand": False,
            "telecom_shadow_expand_alpha_bps": None,
            "telecom_shadow_expand_reason": "NOT_APPLICABLE",
        }


class _ITObserverAdapter(SectorObserver):
    """Adapts ITExpandObserver or stubs to the generic SectorObserver interface."""
    def __init__(self, inner=None):
        if inner is None:
            self._inner = ITExpandObserver()
        else:
            self._inner = inner

    def evaluate_shadow_expand(self, sector: str, **kwargs) -> Dict[str, Any]:
        if hasattr(self._inner, "evaluate"):
            return self._inner.evaluate(
                sector=sector,
                was_deferred=kwargs.get("was_deferred", False),
                deferred_reason=kwargs.get("deferred_reason"),
                deferred_slippage_bps=kwargs.get("deferred_slippage_bps"),
                portfolio_avg_slippage_bps=kwargs.get("portfolio_avg_slippage_bps", 0.0),
                regime_state_smoothed=kwargs.get("regime_state_smoothed", "NORMAL"),
            )
        elif hasattr(self._inner, "evaluate_shadow_expand"):
            return self._inner.evaluate_shadow_expand(sector=sector, **kwargs)
        return {
            "it_shadow_expand": None,
            "it_shadow_alpha_bps": None,
        }


class SectorObserverManager:
    """
    Generic registry for sector shadow-expand observers.
    Replaces hardcoded `telecom_observer` / `it_expand_observer` on the router.
    """

    def __init__(self, observers: Dict[str, SectorObserver]):
        self._observers = observers

    @classmethod
    def default(cls, telecom_observer: Any = None, it_observer: Any = None) -> "SectorObserverManager":
        """Factory that builds the standard institutional observer set."""
        t_obs = telecom_observer if telecom_observer is not None else TelecomExpandObserver(baseline_slippage_bps=12.1)
        i_obs = it_observer if it_observer is not None else ITExpandObserver()

        observers = {
            "TELECOM": _TelecomObserverAdapter(t_obs) if not isinstance(t_obs, _TelecomObserverAdapter) else t_obs,
            "IT": _ITObserverAdapter(i_obs) if not isinstance(i_obs, _ITObserverAdapter) else i_obs,
        }
        return cls(observers)

    def evaluate(self, sector: str, **kwargs) -> Dict[str, Any]:
        """
        Evaluate the shadow-expand signal for the given sector.
        Returns an empty dict if no observer is registered for that sector.
        """
        observer = self._observers.get(sector)
        if observer is None:
            return {}
        return observer.evaluate_shadow_expand(sector=sector, **kwargs)

    def register(self, sector: str, observer: SectorObserver) -> None:
        """Register a new observer for an arbitrary sector."""
        self._observers[sector] = observer

    def has_observer(self, sector: str) -> bool:
        return sector in self._observers

    def evaluate_expansion_candidates(
        self,
        live_slippage_bps: float,
        portfolio_avg_slippage_bps: float,
        regime_state_smoothed: str,
        telecom_expand_window_open: bool,
        market_phase: Any,
    ) -> Dict[str, SectorExpansionSignal]:
        """
        Purely interpretive candidate evaluation and metadata-based policy gating.
        Produces replayable, immutable SectorExpansionSignal objects.
        """
        signals = {}

        # 1. Telecom Sector evaluation
        telecom_obs = self._observers.get("TELECOM")
        if telecom_obs is not None:
            inner_t = getattr(telecom_obs, "_inner", telecom_obs)
            t_name = inner_t.__class__.__name__
            t_version = getattr(inner_t, "version", "unknown")

            t_metrics = {
                "live_slippage_bps": live_slippage_bps,
                "portfolio_avg_slippage_bps": portfolio_avg_slippage_bps,
                "regime_state_smoothed": regime_state_smoothed,
                "telecom_expand_window_open": telecom_expand_window_open,
                "market_phase": str(market_phase),
            }

            t_meta = telecom_obs.evaluate_shadow_expand(
                sector="TELECOM",
                was_deferred=True,
                deferred_shadow_slippage_bps=live_slippage_bps,
                portfolio_realized_slippage_bps=portfolio_avg_slippage_bps,
            )

            # Apply Gating Policy
            eligible = True
            reason = GatingReason.ELIGIBLE.value

            if regime_state_smoothed == "STRESSED":
                eligible = False
                reason = GatingReason.REGIME_BLOCKED_STRESSED.value
            elif not telecom_expand_window_open:
                eligible = False
                reason = GatingReason.SESSION_CLOSED_TELECOM_WINDOW.value
            elif not t_meta.get("telecom_shadow_expand", False):
                eligible = False
                reason = GatingReason.OBSERVER_NOT_ELIGIBLE.value

            alpha_bps = float(t_meta.get("telecom_shadow_expand_alpha_bps") or 0.0)

            signals["TELECOM"] = SectorExpansionSignal(
                sector="TELECOM",
                eligible=eligible,
                alpha_bps=alpha_bps,
                meta=t_meta,
                observer_name=t_name,
                observer_version=t_version,
                source_metrics=t_metrics,
                gating_reason=reason,
                policy_name="TELECOM_EXPANSION_POLICY",
                policy_version="v1",
            )

        # 2. IT Sector evaluation
        it_obs = self._observers.get("IT")
        if it_obs is not None:
            inner_i = getattr(it_obs, "_inner", it_obs)
            i_name = inner_i.__class__.__name__
            i_version = getattr(inner_i, "version", "unknown")

            i_metrics = {
                "live_slippage_bps": live_slippage_bps,
                "portfolio_avg_slippage_bps": portfolio_avg_slippage_bps,
                "regime_state_smoothed": regime_state_smoothed,
                "market_phase": str(market_phase),
            }

            i_meta = it_obs.evaluate_shadow_expand(
                sector="IT",
                was_deferred=True,
                deferred_reason="contention",
                deferred_slippage_bps=live_slippage_bps,
                portfolio_avg_slippage_bps=portfolio_avg_slippage_bps,
                regime_state_smoothed=regime_state_smoothed,
            )

            # Apply Gating Policy
            eligible = True
            reason = GatingReason.ELIGIBLE.value

            # Phase check string/enum check
            phase_str = str(market_phase)
            if hasattr(market_phase, "value"):
                phase_str = str(market_phase.value)
            elif hasattr(market_phase, "name"):
                phase_str = str(market_phase.name)

            if regime_state_smoothed == "STRESSED":
                eligible = False
                reason = GatingReason.REGIME_BLOCKED_STRESSED.value
            elif phase_str == "CLOSE":
                eligible = False
                reason = GatingReason.SESSION_CLOSED_MARKET_PHASE.value
            elif not i_meta.get("it_shadow_expand", False):
                eligible = False
                reason = GatingReason.OBSERVER_NOT_ELIGIBLE.value

            alpha_bps = float(i_meta.get("it_shadow_alpha_bps") or 0.0)

            signals["IT"] = SectorExpansionSignal(
                sector="IT",
                eligible=eligible,
                alpha_bps=alpha_bps,
                meta=i_meta,
                observer_name=i_name,
                observer_version=i_version,
                source_metrics=i_metrics,
                gating_reason=reason,
                policy_name="IT_EXPANSION_POLICY",
                policy_version="v1",
            )

        return signals

    def evaluate_deferred_sector(
        self,
        sector: str,
        was_deferred: bool,
        deferred_shadow_slippage_bps: Optional[float],
        portfolio_realized_slippage_bps: Optional[float],
        regime_state_smoothed: str = "NORMAL",
    ) -> Dict[str, Any]:
        """Backward-compatible shadow evaluation for single deferred sector."""
        observer = self._observers.get(sector)
        if observer is None:
            return {}

        if sector == "TELECOM":
            return observer.evaluate_shadow_expand(
                sector=sector,
                was_deferred=was_deferred,
                deferred_shadow_slippage_bps=deferred_shadow_slippage_bps,
                portfolio_realized_slippage_bps=portfolio_realized_slippage_bps,
                hypothetical_slot_available=True,
            )
        elif sector == "IT":
            return observer.evaluate_shadow_expand(
                sector=sector,
                was_deferred=was_deferred,
                deferred_reason="contention",
                deferred_slippage_bps=deferred_shadow_slippage_bps,
                portfolio_avg_slippage_bps=portfolio_realized_slippage_bps or 0.0,
                regime_state_smoothed=regime_state_smoothed,
            )
        return {}
