from fastapi import APIRouter

router = APIRouter()

@router.post("/ohlcv")
def ingest_ohlcv():
    return {"status": "ingested"}
