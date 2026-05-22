from backend.app.core.portfolio.sector_observer_manager import (
    GATING_TAXONOMY_VERSION,
    GatingReason,
    NORMALIZATION_VERSION,
    SectorObserverManager,
    coerce_gating_reason,
    gating_reason_category,
)
from backend.app.core.utils.market_phase import MarketPhase


class TelecomObserverStub:
    version = "test_telecom_v1"

    def __init__(self, expand=True, alpha=4.0):
        self.expand = expand
        self.alpha = alpha

    def evaluate_shadow_expand(self, **_kwargs):
        return {
            "telecom_shadow_expand": self.expand,
            "telecom_shadow_expand_alpha_bps": self.alpha,
        }


class ITObserverStub:
    version = "test_it_v1"

    def __init__(self, expand=True, alpha=5.0):
        self.expand = expand
        self.alpha = alpha

    def evaluate(self, **_kwargs):
        return {
            "it_shadow_expand": self.expand,
            "it_shadow_alpha_bps": self.alpha,
        }


def test_sector_observer_manager_normalizes_expansion_signals():
    manager = SectorObserverManager.default(
        telecom_observer=TelecomObserverStub(alpha=4.25),
        it_observer=ITObserverStub(alpha=5.5),
    )

    signals = manager.evaluate_expansion_candidates(
        live_slippage_bps=10.0,
        portfolio_avg_slippage_bps=12.1,
        regime_state_smoothed="NORMAL",
        telecom_expand_window_open=True,
        market_phase=MarketPhase.NORMAL,
    )

    assert signals["TELECOM"].eligible is True
    assert signals["TELECOM"].alpha_bps == 4.25
    assert signals["TELECOM"].observer_name == "TelecomObserverStub"
    assert signals["TELECOM"].observer_version == "test_telecom_v1"
    assert signals["TELECOM"].normalization_version == NORMALIZATION_VERSION
    assert signals["TELECOM"].gating_taxonomy_version == GATING_TAXONOMY_VERSION
    assert signals["TELECOM"].gating_reason == GatingReason.ELIGIBLE.value
    assert signals["TELECOM"].policy_name == "TELECOM_EXPANSION_POLICY"
    assert signals["TELECOM"].source_metrics["regime_state_smoothed"] == "NORMAL"
    assert signals["IT"].eligible is True
    assert signals["IT"].alpha_bps == 5.5
    assert signals["IT"].observer_name == "ITObserverStub"
    assert signals["IT"].observer_version == "test_it_v1"
    assert signals["IT"].gating_reason == GatingReason.ELIGIBLE.value


def test_sector_observer_manager_applies_metadata_gates():
    manager = SectorObserverManager.default(
        telecom_observer=TelecomObserverStub(alpha=4.25),
        it_observer=ITObserverStub(alpha=5.5),
    )

    close_signals = manager.evaluate_expansion_candidates(
        live_slippage_bps=10.0,
        portfolio_avg_slippage_bps=12.1,
        regime_state_smoothed="NORMAL",
        telecom_expand_window_open=False,
        market_phase=MarketPhase.CLOSE,
    )

    assert close_signals["TELECOM"].eligible is False
    assert close_signals["IT"].eligible is False
    assert close_signals["TELECOM"].gating_reason == GatingReason.SESSION_CLOSED_TELECOM_WINDOW.value
    assert close_signals["IT"].gating_reason == GatingReason.SESSION_CLOSED_MARKET_PHASE.value

    stressed_signals = manager.evaluate_expansion_candidates(
        live_slippage_bps=10.0,
        portfolio_avg_slippage_bps=12.1,
        regime_state_smoothed="STRESSED",
        telecom_expand_window_open=True,
        market_phase=MarketPhase.NORMAL,
    )

    assert stressed_signals["TELECOM"].eligible is False
    assert stressed_signals["IT"].eligible is False
    assert stressed_signals["TELECOM"].gating_reason == GatingReason.REGIME_BLOCKED_STRESSED.value
    assert stressed_signals["IT"].gating_reason == GatingReason.REGIME_BLOCKED_STRESSED.value


def test_sector_observer_manager_records_observer_rejection_reason():
    manager = SectorObserverManager.default(
        telecom_observer=TelecomObserverStub(expand=False, alpha=0.0),
        it_observer=ITObserverStub(expand=False, alpha=0.0),
    )

    signals = manager.evaluate_expansion_candidates(
        live_slippage_bps=13.0,
        portfolio_avg_slippage_bps=12.1,
        regime_state_smoothed="NORMAL",
        telecom_expand_window_open=True,
        market_phase=MarketPhase.NORMAL,
    )

    assert signals["TELECOM"].eligible is False
    assert signals["TELECOM"].gating_reason == GatingReason.OBSERVER_NOT_ELIGIBLE.value
    assert signals["IT"].eligible is False
    assert signals["IT"].gating_reason == GatingReason.OBSERVER_NOT_ELIGIBLE.value


def test_gating_reason_category_helpers_are_stable():
    assert GatingReason.ELIGIBLE.category == "PASS"
    assert GatingReason.REGIME_BLOCKED_STRESSED.category == "REGIME_BLOCKED"
    assert GatingReason.REGIME_BLOCKED_STRESSED.is_regime_block() is True
    assert GatingReason.SESSION_CLOSED_MARKET_PHASE.category == "SESSION_CLOSED"
    assert GatingReason.SESSION_CLOSED_MARKET_PHASE.is_session_closed() is True
    assert gating_reason_category("SESSION_CLOSED_TELECOM_WINDOW") == "SESSION_CLOSED"


def test_unknown_gating_reason_handling_is_explicit():
    assert GatingReason.UNKNOWN.category == "UNKNOWN"
    assert GatingReason.UNCLASSIFIED.category == "UNKNOWN"
    assert GatingReason.INTERNAL_ERROR.category == "INTERNAL_ERROR"
    assert coerce_gating_reason("unexpected free text") is GatingReason.UNCLASSIFIED
    assert coerce_gating_reason("UNKNOWN").is_unknown() is True
