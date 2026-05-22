from enum import Enum

class AllocationStatus(Enum):
    """
    Formal lifecycle states of an allocation.
    """
    RESERVED = "RESERVED"                 # Provisional capital lock
    APPROVED = "APPROVED"                 # Governance acceptance
    EXECUTING = "EXECUTING"               # Hand-off to broker
    PARTIALLY_FILLED = "PARTIALLY_FILLED" # Broker executed partial quantity
    FILLED = "FILLED"                     # Realized exposure
    CANCELLED = "CANCELLED"               # Order withdrawn before full fill
    REJECTED = "REJECTED"                 # Broker or governance rejection
    RELEASED = "RELEASED"                 # Capital returned to cash buffer

class BrokerOrderStatus(Enum):
    """
    Canonical broker-reported order states.
    """
    PENDING = "PENDING"
    PARTIAL = "PARTIAL"
    FILLED = "FILLED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"

