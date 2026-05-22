"""
watermark_consensus.py — Phase 30: Watermark Consensus

Enforces dependency-scoped progress visibility bounds and monotonic safe watermark barriers.

GEO Constitution §13 compliance:
  - Rule 13.1: Downstream projections cannot bypass dependency-local safe boundaries.
  - Rule 13.6: Visibility is evaluated against dependency-local watermarks, not global minimums.
"""

import logging
from dataclasses import dataclass, asdict
from typing import Dict, List, Optional
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProjectionWatermark:
    """
    State representing progress watermarks and safety barriers for a single projection.
    Timestamps are ISO-8601 strings to satisfy Rule 6.1 (no floats).
    """
    projection_name: str
    stream_position: int
    epoch: int
    updated_at: str
    dependency_safe_watermark: int

    def to_dict(self) -> dict:
        return asdict(self)


class WatermarkConsensusEngine:
    """
    Core engine managing dependency-scoped watermark consensus and execution boundaries.
    """
    def __init__(self):
        # Maps projection_name -> active ProjectionWatermark
        self._watermarks: Dict[str, ProjectionWatermark] = {}

    def get_watermark(self, projection_name: str) -> Optional[ProjectionWatermark]:
        return self._watermarks.get(projection_name)

    def compute_dependency_scoped_watermark(
        self,
        projection_name: str,
        dependencies: List[str],
        projection_checkpoints: Dict[str, int],
        epoch: int = 1
    ) -> ProjectionWatermark:
        """
        Computes the safe visibility boundary for a projection based purely on its specific dependencies.
        Enforces absolute progress monotonicity: computed watermarks can never regress (Guidance #1).
        """
        # If no dependencies, the projection can safely advance up to the absolute stream head
        if not dependencies:
            computed_safe = 999999999999  # conceptually unbounded or head stream pos
        else:
            computed_safe = min(
                (projection_checkpoints.get(dep, 0) for dep in dependencies),
                default=0
            )

        # Retrieve previous watermark to assert/enforce monotonicity
        prev = self._watermarks.get(projection_name)
        prev_pos = prev.stream_position if prev else 0
        prev_safe = prev.dependency_safe_watermark if prev else 0

        # Monotonicity boundary (Guidance #1): safe_watermark_new = max(previous, computed)
        actual_safe = max(prev_safe, computed_safe)
        
        # Stream position is local checkpoint pos
        current_pos = projection_checkpoints.get(projection_name, 0)
        actual_pos = max(prev_pos, current_pos)

        watermark = ProjectionWatermark(
            projection_name=projection_name,
            stream_position=actual_pos,
            epoch=epoch,
            updated_at=datetime.now(timezone.utc).isoformat(),
            dependency_safe_watermark=actual_safe
        )

        self._watermarks[projection_name] = watermark
        return watermark

    def verify_visibility_boundary(self, projection_name: str, target_position: int) -> bool:
        """
        Asserts that a target progress step does not violate dependency-scoped barriers.
        """
        wm = self._watermarks.get(projection_name)
        if not wm:
            return True  # Unregistered projections are not bounded by consensus
        
        # Strict validation: target position must be <= dependency safe watermark (Rule 13.1)
        if target_position > wm.dependency_safe_watermark:
            logger.error(
                f"Dependency Barrier Violation: Projection '{projection_name}' attempted to read up to {target_position}, "
                f"but dependency-scoped watermark consensus limits execution to <= {wm.dependency_safe_watermark}."
            )
            return False
        return True
