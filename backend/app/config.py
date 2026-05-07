from pydantic_settings import BaseSettings
import json
import hashlib

class Settings(BaseSettings):
    PROJECT_NAME: str = "GEO Trading MVP"
    POSTGRES_SERVER: str = "db"
    POSTGRES_USER: str = "postgres"
    POSTGRES_PASSWORD: str = "password"
    POSTGRES_DB: str = "geo_db"
    POSTGRES_PORT: str = "5432"
    
    REDIS_HOST: str = "redis"
    REDIS_PORT: int = 6379

    @property
    def DATABASE_URI(self) -> str:
        return f"postgresql://{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}@{self.POSTGRES_SERVER}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"

    class Config:
        env_file = ".env"

settings = Settings()


class ExecutionGovernanceSettings:
    """
    Immutable execution governance parameters.
    All live routing thresholds, caps, and streak rules MUST live here.
    Never hardcode these values in router, prioritizer, or calibrator logic.
    """
    STRATEGY_VERSION   = "GEO_PHASE11B_v1.0"
    DEPLOYMENT_EPOCH   = 4

    REGIME_AWARE_ROUTING     = True

    BANKING_BASE_CAP       = 3
    BANKING_CONTRACT_CAP   = 2

    LIVE_THRESHOLD     = 70
    WATCH_THRESHOLD    = 55

    CONTRACT_STREAK_REQUIRED = 2
    HOLD_STREAK_REQUIRED     = 2

    TELECOM_EXPAND_CUTOFF    = "14:30"  # IST — hard disable after this time


def get_config_hash() -> str:
    """
    Deterministic SHA-256 hash of all live routing parameters.
    Persisted into every execution audit record for guaranteed replayability.
    Excludes secrets, DB URIs, and runtime env vars.
    """
    gov = ExecutionGovernanceSettings
    payload = {
        "strategy_version":        gov.STRATEGY_VERSION,
        "deployment_epoch":        gov.DEPLOYMENT_EPOCH,
        "regime_aware_routing":    gov.REGIME_AWARE_ROUTING,
        "banking_base_cap":        gov.BANKING_BASE_CAP,
        "banking_contract_cap":    gov.BANKING_CONTRACT_CAP,
        "live_threshold":          gov.LIVE_THRESHOLD,
        "watch_threshold":         gov.WATCH_THRESHOLD,
        "contract_streak_required": gov.CONTRACT_STREAK_REQUIRED,
        "hold_streak_required":    gov.HOLD_STREAK_REQUIRED,
    }
    serialized = json.dumps(payload, sort_keys=True)
    return hashlib.sha256(serialized.encode()).hexdigest()[:16]


governance = ExecutionGovernanceSettings()
