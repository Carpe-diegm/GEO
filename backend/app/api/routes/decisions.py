from fastapi import APIRouter
from backend.app.schemas.decisions import DecisionResponse
from backend.app.core.decision.engine import DecisionEngine

router = APIRouter()

@router.get("/", response_model=list[DecisionResponse])
def get_decisions(symbol: str = None, persona: str = None):
    # Mock data to demonstrate pipeline execution
    signals = [{"type": "bullish_crossover", "strength": 0.8}]
    regime = {"regime": "trending", "confidence": 0.7}
    risk_profile = {"allowed": True, "max_shares": 100}
    
    decision = DecisionEngine.compute_decision(symbol or "UNKNOWN", signals, regime, risk_profile)
    
    return [DecisionResponse(**decision)]
