from enum import Enum, auto

class AllocationStatus(Enum):
    """
    Formal lifecycle states of an allocation.
    """
    RESERVED = "RESERVED"                 # Provisional capital lock
    APPROVED = "APPROVED"                 # Governance acceptance
    EXECUTING = "EXECUTING"               # Hand-off to broker
    PARTIALLY_FILLED = "PARTIALLY_FILLED" # Broker executed partial quantity
    FILLED = "FILLED"                     # Realized exposure
    RELEASED = "RELEASED"                 # Capital returned to cash buffer
