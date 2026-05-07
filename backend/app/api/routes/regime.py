from fastapi import APIRouter

router = APIRouter()

@router.get("/")
def get_regime():
    return {"regime": "unknown"}
