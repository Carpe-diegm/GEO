"""
Phase 24: Declarative Sector Metadata Configuration.

Sector identity is separated from sector behavior.
All routing, weighting, and concentration logic consumes SectorMetadata —
never hardcoded strings or branch logic.
"""
from dataclasses import dataclass, field
from typing import Dict, Optional


@dataclass
class SectorMetadata:
    """
    Declarative behavioral parameters for a single sector.
    The sector itself contains NO logic — only configuration.
    """
    sector_key: str           # Canonical identifier (e.g. "BANKING", "ENERGY")
    base_weight: float        # Base allocation weight (0.0 - 1.0)
    cap_pct: float            # Max portfolio exposure allowed for this sector
    volatility_class: str     # "LOW", "MEDIUM", "HIGH"
    liquidity_profile: float  # 0.0 (illiquid) → 1.0 (fully liquid)
    expand_cutoff_ist: Optional[str] = None  # e.g. "14:30" — hard disable after this IST time


# ─────────────────────────────────────────────────────────
# Default institutional sector registry.
# This is the single source of truth for sector behavior.
# ─────────────────────────────────────────────────────────
DEFAULT_SECTOR_REGISTRY: Dict[str, SectorMetadata] = {
    "BANKING": SectorMetadata(
        sector_key="BANKING",
        base_weight=0.15,
        cap_pct=0.40,
        volatility_class="MEDIUM",
        liquidity_profile=1.0,
    ),
    "IT": SectorMetadata(
        sector_key="IT",
        base_weight=0.10,
        cap_pct=0.30,
        volatility_class="LOW",
        liquidity_profile=0.9,
    ),
    "TELECOM": SectorMetadata(
        sector_key="TELECOM",
        base_weight=0.05,
        cap_pct=0.20,
        volatility_class="MEDIUM",
        liquidity_profile=0.8,
        expand_cutoff_ist="14:30",
    ),
    "ENERGY": SectorMetadata(
        sector_key="ENERGY",
        base_weight=0.08,
        cap_pct=0.25,
        volatility_class="HIGH",
        liquidity_profile=0.75,
    ),
    "FMCG": SectorMetadata(
        sector_key="FMCG",
        base_weight=0.07,
        cap_pct=0.20,
        volatility_class="LOW",
        liquidity_profile=0.85,
    ),
    "AUTO": SectorMetadata(
        sector_key="AUTO",
        base_weight=0.06,
        cap_pct=0.20,
        volatility_class="MEDIUM",
        liquidity_profile=0.8,
    ),
}
