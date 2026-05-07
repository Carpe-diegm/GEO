from fastapi import APIRouter
from backend.app.schemas.decisions import SignalResponse
from backend.app.core.signals.detectors import SignalDetector

router = APIRouter()

@router.get("/", response_model=list[SignalResponse])
def get_signals(symbol: str = None):
    # Mocking actual DB call / Engine execution for the API response
    mock_signal = SignalDetector.detect_crossovers(50.0, 48.0, 47.0, 48.5)
    
    if symbol:
        return [SignalResponse(symbol=symbol, timeframe="1d", signal_type=mock_signal["type"], strength=mock_signal["strength"])]
    return []
