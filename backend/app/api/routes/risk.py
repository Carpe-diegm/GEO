from fastapi import APIRouter

router = APIRouter()

@router.get("/")
def get_risk_profile(symbol: str = None):
    return {"risk_profile": {}}
