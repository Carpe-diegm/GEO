import pytest
from backend.app.core.portfolio.portfolio_manager import PortfolioManager
from backend.app.core.portfolio.weight_calculator import WeightCalculator

def test_allocation_invariants():
    pm = PortfolioManager(initial_capital_usd=100_000.0)
    
    # Fake total exposure cap test
    pm.max_total_exposure_pct = 0.50 # cap to 50%
    pm.sector_exposures_usd["BANKING"] = 40_000.0 # 40%
    
    snapshot = pm.generate_snapshot()
    
    final_weight, dt = WeightCalculator.calculate_weight("BANKING", 2.0, "HIGH", "NORMAL", 1.0)
    # base=0.15, HIGH=1.5, NORMAL=1.0 -> 0.225 (22.5%)
    assert final_weight == 0.225
    
    # Enforce total exposure invariant
    total_exposure = snapshot.total_exposure_pct
    scaled_by_invariant = False
    if total_exposure + final_weight > pm.max_total_exposure_pct:
        final_weight = pm.max_total_exposure_pct - total_exposure
        scaled_by_invariant = True
        
    assert scaled_by_invariant is True
    # total exposure was 40%, max is 50%, so remaining is 10%
    assert final_weight == 0.10
    
def test_sector_cap_invariant():
    pm = PortfolioManager(initial_capital_usd=100_000.0)
    pm.sector_caps_pct["IT"] = 0.20 # cap IT to 20%
    pm.sector_exposures_usd["IT"] = 15_000.0 # 15%
    
    snapshot = pm.generate_snapshot()
    
    final_weight, dt = WeightCalculator.calculate_weight("IT", 2.0, "HIGH", "NORMAL", 1.0)
    # base=0.10, HIGH=1.5, NORMAL=1.0 -> 0.15 (15%)
    assert final_weight == 0.15
    
    # Enforce sector cap invariant
    sector_cap = pm.sector_caps_pct.get("IT", 1.0)
    sector_exposure = snapshot.sector_exposures_pct.get("IT", 0.0)
    scaled_by_invariant = False
    
    if sector_exposure + final_weight > sector_cap:
        final_weight = min(final_weight, sector_cap - sector_exposure)
        scaled_by_invariant = True
        
    assert scaled_by_invariant is True
    # IT exposure was 15%, max is 20%, so remaining is 5%
    assert round(final_weight, 4) == 0.05
