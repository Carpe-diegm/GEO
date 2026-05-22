import logging
import uuid
from typing import Dict, Optional
from dataclasses import dataclass, field
import time
from backend.app.models.lifecycle import AllocationStatus

logger = logging.getLogger(__name__)

ALLOWED_TRANSITIONS = {
    AllocationStatus.RESERVED: (AllocationStatus.APPROVED, AllocationStatus.RELEASED),
    AllocationStatus.APPROVED: (AllocationStatus.EXECUTING, AllocationStatus.RELEASED),
    AllocationStatus.EXECUTING: (
        AllocationStatus.PARTIALLY_FILLED,
        AllocationStatus.FILLED,
        AllocationStatus.RELEASED,
    ),
    AllocationStatus.PARTIALLY_FILLED: (AllocationStatus.FILLED, AllocationStatus.RELEASED),
}

@dataclass
class AllocationRecord:
    allocation_plan_id: str
    sector: str
    amount_usd: float
    status: AllocationStatus
    filled_amount_usd: float = 0.0
    created_at: float = field(default_factory=time.time)

    @property
    def pending_amount_usd(self) -> float:
        return max(self.amount_usd - self.filled_amount_usd, 0.0)

@dataclass
class PortfolioSnapshot:
    """
    Immutable representation of portfolio state at a specific point in time.
    Used for replay determinism.
    """
    snapshot_id: str
    timestamp: float
    total_capital_usd: float
    available_cash_usd: float
    total_exposure_pct: float
    sector_exposures_pct: Dict[str, float]
    pending_allocations_usd: float

class PortfolioManager:
    """
    Stateful owner of portfolio truth.
    Maintains current exposure, cash, and sector concentrations.
    Generates deterministic snapshots for allocation plans.
    """
    def __init__(self, initial_capital_usd: float = 1_000_000.0, sector_caps_pct: Optional[Dict[str, float]] = None):
        self.total_capital_usd = initial_capital_usd
        self.available_cash_usd = initial_capital_usd
        
        # Current realized exposures
        self.sector_exposures_usd: Dict[str, float] = {}
        
        # Hard invariants
        self.max_total_exposure_pct = 1.0 # 100%
        self.sector_caps_pct = sector_caps_pct or {
            "BANKING": 0.40,
            "IT": 0.30,
            "TELECOM": 0.20
        }

        # Track pending (PROPOSED/APPROVED) but not yet FILLED
        self.pending_allocations_usd = 0.0
        self.allocations: Dict[str, AllocationRecord] = {}
        self.reservation_timeout_ms = 30000.0 # 30 seconds default

    def _realized_total_usd(self) -> float:
        return sum(self.sector_exposures_usd.values())

    def _pending_sector_usd(self, sector: str) -> float:
        return sum(
            record.pending_amount_usd
            for record in self.allocations.values()
            if record.sector == sector
            and record.status in {
                AllocationStatus.RESERVED,
                AllocationStatus.APPROVED,
                AllocationStatus.EXECUTING,
                AllocationStatus.PARTIALLY_FILLED,
            }
        )

    def get_sector_exposure_pct(self, sector: str) -> float:
        return self.sector_exposures_usd.get(sector, 0.0) / self.total_capital_usd

    def get_total_exposure_pct(self) -> float:
        return self._realized_total_usd() / self.total_capital_usd

    def get_total_economic_exposure_pct(self) -> float:
        """
        Realized plus pending exposure. This is the cap-enforcement view.
        """
        total_exposed_usd = self._realized_total_usd() + self.pending_allocations_usd
        return total_exposed_usd / self.total_capital_usd

    def generate_snapshot(self) -> PortfolioSnapshot:
        """
        Creates an immutable snapshot of the current state for deterministic replay linkage.
        """
        return PortfolioSnapshot(
            snapshot_id=str(uuid.uuid4()),
            timestamp=time.time(),
            total_capital_usd=self.total_capital_usd,
            available_cash_usd=self.available_cash_usd,
            total_exposure_pct=self.get_total_exposure_pct(),
            sector_exposures_pct={
                sector: self.get_sector_exposure_pct(sector)
                for sector in self.sector_exposures_usd.keys()
            },
            pending_allocations_usd=self.pending_allocations_usd
        )

    def reserve_capital(self, allocation_plan_id: str, sector: str, amount_usd: float) -> bool:
        """
        Reserves capital for a generated AllocationPlan.
        """
        # Cleanup stale reservations before validating limits
        self.cleanup_stale_reservations()
        
        if amount_usd <= 0.0 or allocation_plan_id in self.allocations:
            return False

        # Exposure invariant check: realized + pending must remain inside caps.
        total_exp = self.get_total_economic_exposure_pct()
        requested_pct = amount_usd / self.total_capital_usd
        if total_exp + requested_pct > self.max_total_exposure_pct:
            return False
            
        sector_exp_usd = self.sector_exposures_usd.get(sector, 0.0) + self._pending_sector_usd(sector)
        sector_cap = self.sector_caps_pct.get(sector, 1.0)
        if (sector_exp_usd / self.total_capital_usd) + requested_pct > sector_cap:
            return False
            
        if self.available_cash_usd >= amount_usd:
            self.available_cash_usd -= amount_usd
            self.pending_allocations_usd += amount_usd
            self.allocations[allocation_plan_id] = AllocationRecord(
                allocation_plan_id=allocation_plan_id,
                sector=sector,
                amount_usd=amount_usd,
                status=AllocationStatus.RESERVED
            )
            return True
        return False

    def reduce_reserved_amount(self, allocation_plan_id: str, adjusted_amount_usd: float) -> bool:
        """
        Reduce a RESERVED allocation before governance approval.
        This keeps APPROVED itself free of exposure mutation.
        """
        if allocation_plan_id not in self.allocations:
            return False

        record = self.allocations[allocation_plan_id]
        if record.status != AllocationStatus.RESERVED:
            raise ValueError("Reserved amount can only be reduced before approval")

        if adjusted_amount_usd < 0.0 or adjusted_amount_usd > record.amount_usd:
            raise ValueError("Reserved amount reduction cannot increase exposure")

        released_amt = record.amount_usd - adjusted_amount_usd
        self.available_cash_usd += released_amt
        self.pending_allocations_usd -= released_amt
        record.amount_usd = adjusted_amount_usd
        self._assert_non_negative_accounting()
        return True

    def transition_state(self, allocation_plan_id: str, target_state: AllocationStatus, adjusted_amount_usd: Optional[float] = None) -> bool:
        """
        Transition an allocation to a new state and mutate portfolio accordingly.
        """
        if allocation_plan_id not in self.allocations:
            return False
            
        record = self.allocations[allocation_plan_id]

        if target_state not in ALLOWED_TRANSITIONS.get(record.status, ()):
            logger.warning(
                "ALLOCATION_TRANSITION_REJECTED allocation_plan_id=%s from_state=%s to_state=%s",
                allocation_plan_id,
                record.status.name,
                target_state.name,
            )
            raise ValueError(f"Illegal transition: {record.status.name} -> {target_state.name}")

        if target_state == AllocationStatus.APPROVED:
            self._assert_approval_no_mutation(record, adjusted_amount_usd)
                
        elif target_state == AllocationStatus.PARTIALLY_FILLED:
            self._apply_partial_fill(record, adjusted_amount_usd)

        elif target_state == AllocationStatus.FILLED:
            self._apply_full_fill(record)
            
        elif target_state == AllocationStatus.RELEASED:
            self._apply_release(record)

        record.status = target_state
        self._assert_non_negative_accounting()
        return True

    def _assert_approval_no_mutation(
        self,
        record: AllocationRecord,
        adjusted_amount_usd: Optional[float],
    ) -> None:
        """
        APPROVED is governance-only. Reservation reductions must happen while the
        allocation is still RESERVED, before this transition.
        """
        if adjusted_amount_usd is None:
            return

        if abs(adjusted_amount_usd - record.amount_usd) > 1e-9:
            raise ValueError("APPROVED does not mutate exposure; reduce reservation before approval")

    def _apply_partial_fill(
        self,
        record: AllocationRecord,
        cumulative_filled_amount_usd: Optional[float],
    ) -> None:
        if cumulative_filled_amount_usd is None:
            raise ValueError("PARTIALLY_FILLED requires cumulative filled amount")

        if (
            cumulative_filled_amount_usd <= record.filled_amount_usd
            or cumulative_filled_amount_usd >= record.amount_usd
        ):
            raise ValueError("Partial fill must increase filled amount and remain below reserved amount")

        incremental_fill = cumulative_filled_amount_usd - record.filled_amount_usd
        self.pending_allocations_usd -= incremental_fill
        self.sector_exposures_usd[record.sector] = (
            self.sector_exposures_usd.get(record.sector, 0.0) + incremental_fill
        )
        record.filled_amount_usd = cumulative_filled_amount_usd

    def _apply_full_fill(self, record: AllocationRecord) -> None:
        remaining_fill = record.pending_amount_usd
        self.pending_allocations_usd -= remaining_fill
        self.sector_exposures_usd[record.sector] = (
            self.sector_exposures_usd.get(record.sector, 0.0) + remaining_fill
        )
        record.filled_amount_usd = record.amount_usd

    def _apply_release(self, record: AllocationRecord) -> None:
        released_amt = record.pending_amount_usd
        self.pending_allocations_usd -= released_amt
        self.available_cash_usd += released_amt
        record.amount_usd = record.filled_amount_usd

    def _assert_non_negative_accounting(self) -> None:
        if self.pending_allocations_usd < -1e-9:
            raise ValueError("Pending allocations became negative")
        if self.available_cash_usd < -1e-9:
            raise ValueError("Available cash became negative")

        self.pending_allocations_usd = max(self.pending_allocations_usd, 0.0)
        self.available_cash_usd = max(self.available_cash_usd, 0.0)

    def cleanup_stale_reservations(self):
        """
        Sweep timed-out reservations and deterministicly return capital.
        """
        now = time.time()
        stale_ids = []
        for aid, record in self.allocations.items():
            if record.status == AllocationStatus.RESERVED:
                if (now - record.created_at) * 1000.0 > self.reservation_timeout_ms:
                    stale_ids.append(aid)
                    
        for aid in stale_ids:
            self.transition_state(aid, AllocationStatus.RELEASED)

    # Legacy compat methods (if needed temporarily, but we should migrate off them)
    def commit_fill(self, sector: str, filled_amount_usd: float):
        pass # Migrated to transition_state
        
    def release_capital(self, amount_usd: float):
        pass # Migrated to transition_state
