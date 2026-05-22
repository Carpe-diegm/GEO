import random
import time
import uuid
from dataclasses import dataclass, asdict
from typing import Optional, Protocol, Dict, Any, List
from backend.app.models.lifecycle import BrokerOrderStatus
from backend.app.adapters.zerodha.client import ZerodhaClient

ORDER_INTENT_SCHEMA_VERSION = "order_intent_v1"
EXECUTION_REPORT_SCHEMA_VERSION = "execution_report_v1"

@dataclass(frozen=True)
class OrderIntent:
    execution_request_id: str
    allocation_plan_id: str
    execution_session_id: str
    idempotency_key: str
    symbol: str
    side: str  # BUY / SELL
    qty: int
    order_type: str  # LIMIT / MARKET
    limit_price: Optional[float] = None
    time_in_force: str = "DAY"
    created_at: float = None

    def __post_init__(self):
        if self.created_at is None:
            object.__setattr__(self, "created_at", time.time())

    def to_dict(self) -> dict:
        d = asdict(self)
        d["schema_version"] = ORDER_INTENT_SCHEMA_VERSION
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "OrderIntent":
        data_copy = data.copy()
        data_copy.pop("schema_version", None)
        return cls(**data_copy)

@dataclass(frozen=True)
class ExecutionReport:
    execution_report_id: str
    execution_request_id: str
    execution_session_id: str
    broker_order_id: str
    broker_status: BrokerOrderStatus
    filled_qty: int
    remaining_qty: int
    avg_fill_price: float
    reported_at: float
    broker_latency_ms: float
    exchange_execution_id: Optional[str] = None
    broker_event_sequence: int = 0
    exchange_timestamp: Optional[float] = None
    reject_reason: Optional[str] = None

    def to_dict(self) -> dict:
        d = asdict(self)
        d["broker_status"] = self.broker_status.value
        d["schema_version"] = EXECUTION_REPORT_SCHEMA_VERSION
        return d

    @classmethod
    def from_dict(cls, data: dict) -> "ExecutionReport":
        data_copy = data.copy()
        data_copy.pop("schema_version", None)
        if "broker_status" in data_copy and isinstance(data_copy["broker_status"], str):
            data_copy["broker_status"] = BrokerOrderStatus(data_copy["broker_status"])
        return cls(**data_copy)

class BrokerAdapter(Protocol):
    def submit_order(self, intent: OrderIntent) -> ExecutionReport:
        """Submit a new order intent to the broker."""
        ...

    def cancel_order(self, broker_order_id: str) -> ExecutionReport:
        """Cancel an existing broker order."""
        ...

    def query_order(self, broker_order_id: str) -> ExecutionReport:
        """Query status of a broker order."""
        ...

class PaperBrokerAdapterV2:
    """
    Paper Broker implementing BrokerAdapter protocol.
    Simulates realistic market latency, spread slippage, and fill dynamics.
    """
    def __init__(self, base_latency_ms: float = 50.0, default_price: float = 100.0):
        self.base_latency_ms = base_latency_ms
        self.default_price = default_price
        self.orders: Dict[str, ExecutionReport] = {}

    def submit_order(self, intent: OrderIntent) -> ExecutionReport:
        start_time = time.time()
        # Simulate local network/execution jitter
        latency = self.base_latency_ms + random.uniform(5.0, 30.0)
        time.sleep(latency / 1000.0)

        # Determine price (use limit price if LIMIT, else default)
        fill_price = intent.limit_price if intent.order_type == "LIMIT" and intent.limit_price else self.default_price
        
        # Add basic simulated market slippage for market orders
        if intent.order_type == "MARKET":
            slippage_pct = random.uniform(0.0001, 0.0005)  # 1 to 5 bps slippage
            if intent.side == "BUY":
                fill_price *= (1.0 + slippage_pct)
            else:
                fill_price *= (1.0 - slippage_pct)

        broker_order_id = f"PAPER_{uuid.uuid4().hex[:8]}"
        exchange_exec_id = f"EX_{uuid.uuid4().hex[:12]}"
        
        report = ExecutionReport(
            execution_report_id=f"ER_{uuid.uuid4().hex[:8]}",
            execution_request_id=intent.execution_request_id,
            execution_session_id=intent.execution_session_id,
            broker_order_id=broker_order_id,
            exchange_execution_id=exchange_exec_id,
            broker_event_sequence=1,
            broker_status=BrokerOrderStatus.FILLED,
            filled_qty=intent.qty,
            remaining_qty=0,
            avg_fill_price=round(fill_price, 4),
            exchange_timestamp=time.time(),
            reported_at=time.time(),
            broker_latency_ms=latency,
            reject_reason=None
        )
        self.orders[broker_order_id] = report
        return report

    def cancel_order(self, broker_order_id: str) -> ExecutionReport:
        if broker_order_id not in self.orders:
            raise ValueError(f"Order {broker_order_id} not found")
        prev_report = self.orders[broker_order_id]
        
        # If it was already filled, it can't be cancelled, but we return its filled state
        if prev_report.broker_status == BrokerOrderStatus.FILLED:
            return prev_report
            
        latency = self.base_latency_ms + random.uniform(2.0, 10.0)
        time.sleep(latency / 1000.0)

        report = ExecutionReport(
            execution_report_id=f"ER_{uuid.uuid4().hex[:8]}",
            execution_request_id=prev_report.execution_request_id,
            execution_session_id=prev_report.execution_session_id,
            broker_order_id=broker_order_id,
            exchange_execution_id=prev_report.exchange_execution_id,
            broker_event_sequence=prev_report.broker_event_sequence + 1,
            broker_status=BrokerOrderStatus.CANCELLED,
            filled_qty=0,
            remaining_qty=prev_report.remaining_qty,
            avg_fill_price=0.0,
            exchange_timestamp=time.time(),
            reported_at=time.time(),
            broker_latency_ms=latency,
            reject_reason="User cancelled"
        )
        self.orders[broker_order_id] = report
        return report

    def query_order(self, broker_order_id: str) -> ExecutionReport:
        if broker_order_id not in self.orders:
            raise ValueError(f"Order {broker_order_id} not found")
        return self.orders[broker_order_id]

class ZerodhaBrokerAdapter:
    """
    Zerodha Broker Adapter wrapping the low-level ZerodhaClient.
    Translates raw client responses to formal ExecutionReports.
    """
    def __init__(self, client: ZerodhaClient, base_latency_ms: float = 60.0):
        self.client = client
        self.base_latency_ms = base_latency_ms
        self.orders: Dict[str, ExecutionReport] = {}

    def submit_order(self, intent: OrderIntent) -> ExecutionReport:
        start_time = time.time()
        
        # Call the underlying ZerodhaClient
        # Notice that ZerodhaClient.place_order has retry and backoff logic
        response = self.client.place_order(
            client_order_id=intent.idempotency_key,
            symbol=intent.symbol,
            qty=intent.qty,
            transaction_type=intent.side,
            order_type=intent.order_type,
            price=intent.limit_price
        )
        
        latency = (time.time() - start_time) * 1000.0
        
        broker_order_id = response.get("broker_order_id", f"ZK_FAILED_{uuid.uuid4().hex[:4]}")
        status = BrokerOrderStatus.FILLED if response.get("status") == "SUCCESS" else BrokerOrderStatus.REJECTED
        reject_reason = response.get("reason") if status == BrokerOrderStatus.REJECTED else None
        
        fill_price = intent.limit_price if intent.limit_price else 100.0  # Placeholder/mid if not returned
        
        report = ExecutionReport(
            execution_report_id=f"ER_{uuid.uuid4().hex[:8]}",
            execution_request_id=intent.execution_request_id,
            execution_session_id=intent.execution_session_id,
            broker_order_id=broker_order_id,
            exchange_execution_id=f"EX_{uuid.uuid4().hex[:12]}" if status == BrokerOrderStatus.FILLED else None,
            broker_event_sequence=1,
            broker_status=status,
            filled_qty=intent.qty if status == BrokerOrderStatus.FILLED else 0,
            remaining_qty=0 if status == BrokerOrderStatus.FILLED else intent.qty,
            avg_fill_price=fill_price if status == BrokerOrderStatus.FILLED else 0.0,
            exchange_timestamp=response.get("timestamp"),
            reported_at=time.time(),
            broker_latency_ms=latency,
            reject_reason=reject_reason
        )
        
        self.orders[broker_order_id] = report
        return report

    def cancel_order(self, broker_order_id: str) -> ExecutionReport:
        start_time = time.time()
        response = self.client.cancel_order(broker_order_id)
        latency = (time.time() - start_time) * 1000.0
        
        prev_report = self.orders.get(broker_order_id)
        exec_req_id = prev_report.execution_request_id if prev_report else "UNKNOWN"
        exec_sess_id = prev_report.execution_session_id if prev_report else "UNKNOWN"
        
        status = BrokerOrderStatus.CANCELLED if response.get("status") == "SUCCESS" else BrokerOrderStatus.REJECTED
        
        report = ExecutionReport(
            execution_report_id=f"ER_{uuid.uuid4().hex[:8]}",
            execution_request_id=exec_req_id,
            execution_session_id=exec_sess_id,
            broker_order_id=broker_order_id,
            broker_status=status,
            filled_qty=0,
            remaining_qty=prev_report.remaining_qty if prev_report else 0,
            avg_fill_price=0.0,
            reported_at=time.time(),
            broker_latency_ms=latency,
            reject_reason=None if status == BrokerOrderStatus.CANCELLED else "Cancel failed"
        )
        self.orders[broker_order_id] = report
        return report

    def query_order(self, broker_order_id: str) -> ExecutionReport:
        if broker_order_id not in self.orders:
            raise ValueError(f"Order {broker_order_id} not found")
        return self.orders[broker_order_id]
