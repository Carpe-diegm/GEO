from fastapi import FastAPI
from backend.app.api.routes import (
    health, ingest, signals, decisions, regime, risk,
    observability, intents, paper, live,
)

app = FastAPI(title="GEO Trading MVP API", version="0.1.0")

app.include_router(health.router, prefix="/health", tags=["health"])
app.include_router(ingest.router, prefix="/ingest", tags=["ingest"])
app.include_router(signals.router, prefix="/signals", tags=["signals"])
app.include_router(decisions.router, prefix="/decisions", tags=["decisions"])
app.include_router(regime.router, prefix="/regime", tags=["regime"])
app.include_router(risk.router,          prefix="/risk-profile", tags=["risk"])
app.include_router(observability.router, prefix="/observability", tags=["observability"])
app.include_router(intents.router,       prefix="",               tags=["intents"])
app.include_router(paper.router,         prefix="",               tags=["paper-trading"])
app.include_router(live.router,          prefix="",               tags=["live-trading"])

@app.get("/")
def read_root():
    return {"message": "GEO Trading MVP API is running"}
