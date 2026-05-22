import pytest
from backend.app.core.portfolio.portfolio_manager import PortfolioManager
from backend.app.core.portfolio.weight_calculator import WeightCalculator

def test_replay_determinism():
    pm1 = PortfolioManager(initial_capital_usd=100_000.0)
    pm1.sector_exposures_usd["BANKING"] = 20_000.0
    
    pm2 = PortfolioManager(initial_capital_usd=100_000.0)
    pm2.sector_exposures_usd["BANKING"] = 20_000.0
    
    # same portfolio snapshot + same intent metrics + same policy = identical allocations
    snap1 = pm1.generate_snapshot()
    snap2 = pm2.generate_snapshot()
    
    w1, dt1 = WeightCalculator.calculate_weight("BANKING", 1.5, "HIGH", "VOLATILE", 1.0)
    w2, dt2 = WeightCalculator.calculate_weight("BANKING", 1.5, "HIGH", "VOLATILE", 1.0)
    
    assert w1 == w2
    assert dt1 == dt2
    assert snap1.total_exposure_pct == snap2.total_exposure_pct
