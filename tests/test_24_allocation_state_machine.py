import pytest

from backend.app.core.portfolio.portfolio_manager import PortfolioManager
from backend.app.models.lifecycle import AllocationStatus


def test_approval_does_not_mutate_realized_exposure():
    pm = PortfolioManager(initial_capital_usd=100_000.0)

    assert pm.reserve_capital("plan-1", "TELECOM", 10_000.0) is True
    assert pm.available_cash_usd == 90_000.0
    assert pm.pending_allocations_usd == 10_000.0
    assert pm.sector_exposures_usd.get("TELECOM", 0.0) == 0.0

    assert pm.transition_state("plan-1", AllocationStatus.APPROVED) is True

    assert pm.available_cash_usd == 90_000.0
    assert pm.pending_allocations_usd == 10_000.0
    assert pm.sector_exposures_usd.get("TELECOM", 0.0) == 0.0


def test_reserved_amount_reduction_happens_before_approval():
    pm = PortfolioManager(initial_capital_usd=100_000.0)

    assert pm.reserve_capital("plan-1", "TELECOM", 10_000.0) is True
    assert pm.reduce_reserved_amount("plan-1", 7_500.0) is True

    assert pm.available_cash_usd == 92_500.0
    assert pm.pending_allocations_usd == 7_500.0
    assert pm.allocations["plan-1"].status == AllocationStatus.RESERVED

    assert pm.transition_state("plan-1", AllocationStatus.APPROVED) is True
    assert pm.available_cash_usd == 92_500.0
    assert pm.pending_allocations_usd == 7_500.0
    assert pm.sector_exposures_usd.get("TELECOM", 0.0) == 0.0


def test_approved_transition_rejects_exposure_mutation():
    pm = PortfolioManager(initial_capital_usd=100_000.0)

    assert pm.reserve_capital("plan-1", "TELECOM", 10_000.0) is True

    with pytest.raises(ValueError, match="APPROVED does not mutate exposure"):
        pm.transition_state("plan-1", AllocationStatus.APPROVED, adjusted_amount_usd=7_500.0)

    assert pm.allocations["plan-1"].status == AllocationStatus.RESERVED
    assert pm.available_cash_usd == 90_000.0
    assert pm.pending_allocations_usd == 10_000.0
    assert pm.sector_exposures_usd.get("TELECOM", 0.0) == 0.0


def test_partial_fill_then_release_preserves_realized_exposure():
    pm = PortfolioManager(initial_capital_usd=100_000.0)

    assert pm.reserve_capital("plan-1", "IT", 10_000.0) is True
    assert pm.transition_state("plan-1", AllocationStatus.APPROVED) is True
    assert pm.transition_state("plan-1", AllocationStatus.EXECUTING) is True

    assert pm.transition_state(
        "plan-1",
        AllocationStatus.PARTIALLY_FILLED,
        adjusted_amount_usd=4_000.0,
    ) is True

    assert pm.pending_allocations_usd == 6_000.0
    assert pm.sector_exposures_usd["IT"] == 4_000.0
    assert pm.available_cash_usd == 90_000.0

    assert pm.transition_state("plan-1", AllocationStatus.RELEASED) is True

    assert pm.pending_allocations_usd == 0.0
    assert pm.sector_exposures_usd["IT"] == 4_000.0
    assert pm.available_cash_usd == 96_000.0


def test_illegal_transition_rejected_without_state_or_accounting_mutation(caplog):
    pm = PortfolioManager(initial_capital_usd=100_000.0)

    assert pm.reserve_capital("plan-1", "TELECOM", 10_000.0) is True
    assert pm.transition_state("plan-1", AllocationStatus.APPROVED) is True
    assert pm.transition_state("plan-1", AllocationStatus.EXECUTING) is True
    assert pm.transition_state("plan-1", AllocationStatus.FILLED) is True

    before_status = pm.allocations["plan-1"].status
    before_pending = pm.pending_allocations_usd
    before_available = pm.available_cash_usd
    before_exposure = dict(pm.sector_exposures_usd)

    with pytest.raises(ValueError, match="Illegal transition: FILLED -> RESERVED"):
        pm.transition_state("plan-1", AllocationStatus.RESERVED)

    assert pm.allocations["plan-1"].status == before_status
    assert pm.pending_allocations_usd == before_pending
    assert pm.available_cash_usd == before_available
    assert pm.sector_exposures_usd == before_exposure
    assert "ALLOCATION_TRANSITION_REJECTED" in caplog.text


def test_pending_plus_realized_sector_exposure_enforces_cap():
    pm = PortfolioManager(initial_capital_usd=100_000.0)
    pm.sector_caps_pct["IT"] = 0.20
    pm.sector_exposures_usd["IT"] = 10_000.0

    assert pm.reserve_capital("plan-1", "IT", 8_000.0) is True
    assert pm.reserve_capital("plan-2", "IT", 3_000.0) is False

    assert pm.pending_allocations_usd == 8_000.0
    assert pm.sector_exposures_usd["IT"] == 10_000.0


def test_adding_energy_metadata_does_not_change_banking_allocation_behavior():
    default_pm = PortfolioManager(initial_capital_usd=100_000.0)
    extended_pm = PortfolioManager(
        initial_capital_usd=100_000.0,
        sector_caps_pct={
            "BANKING": 0.40,
            "IT": 0.30,
            "TELECOM": 0.20,
            "ENERGY": 0.15,
        },
    )

    assert default_pm.reserve_capital("banking-plan", "BANKING", 15_000.0) is True
    assert extended_pm.reserve_capital("banking-plan", "BANKING", 15_000.0) is True

    assert default_pm.available_cash_usd == extended_pm.available_cash_usd
    assert default_pm.pending_allocations_usd == extended_pm.pending_allocations_usd
    assert default_pm.get_sector_exposure_pct("BANKING") == extended_pm.get_sector_exposure_pct("BANKING")
    assert default_pm.get_total_economic_exposure_pct() == extended_pm.get_total_economic_exposure_pct()
