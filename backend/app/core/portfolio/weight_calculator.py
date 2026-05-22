"""
Phase 24: Pure deterministic weight calculator.
Now consumes SectorMetadata instead of hardcoded BASE_WEIGHTS.
Same inputs → same outputs. No hidden state.
"""
from typing import Dict, Tuple, Optional
from backend.app.config_sector import SectorMetadata, DEFAULT_SECTOR_REGISTRY


class WeightCalculator:
    """
    Pure, deterministic function for calculating capital allocation weights.
    Sector behavior is injected via SectorMetadata — no hardcoded sector strings.
    """

    REGIME_MULTIPLIERS = {
        "NORMAL":   1.0,
        "VOLATILE": 0.6,
        "STRESSED": 0.3,
    }

    CONFIDENCE_MULTIPLIERS = {
        "HIGH":   1.5,
        "MEDIUM": 1.0,
        "LOW":    0.5,
    }

    @classmethod
    def calculate_weight(
        cls,
        sector: str,
        alpha_gap: float,
        confidence_bucket: str,
        regime_state: str,
        liquidity_profile: float = 1.0,
        sector_registry: Optional[Dict[str, SectorMetadata]] = None,
    ) -> Tuple[float, Dict[str, float]]:
        """
        Returns (final_weight_pct, derivation_tree).

        Derivation tree persists the exact parameters used — required for
        institutional explainability and replay reconstruction.
        """
        registry = sector_registry or DEFAULT_SECTOR_REGISTRY
        meta = registry.get(sector)

        # Sector unknown to registry: use a conservative default
        base_weight = meta.base_weight if meta else 0.03

        # Use sector's own liquidity profile if caller hasn't overridden
        effective_liquidity = min(liquidity_profile, meta.liquidity_profile if meta else 1.0)

        regime_multiplier     = cls.REGIME_MULTIPLIERS.get(regime_state, 0.5)
        confidence_multiplier = cls.CONFIDENCE_MULTIPLIERS.get(confidence_bucket, 1.0)
        liquidity_multiplier  = min(1.0, effective_liquidity)

        final_weight = (
            base_weight
            * confidence_multiplier
            * regime_multiplier
            * liquidity_multiplier
        )

        derivation_tree = {
            "base_weight":            base_weight,
            "confidence_multiplier":  confidence_multiplier,
            "regime_multiplier":      regime_multiplier,
            "liquidity_multiplier":   liquidity_multiplier,
            "final_weight":           final_weight,
        }

        return final_weight, derivation_tree
