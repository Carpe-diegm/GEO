from enum import Enum

class ChaosMode(str, Enum):
    CLUSTER_COLLAPSE = "cluster_collapse"
    SPARSE_EXPLOSION = "sparse_explosion"
    BURST_INTERLEAVING = "burst_interleaving"
    FEEDBACK_AMPLIFICATION = "feedback_amplification"
    SNAPSHOT_EDGE = "snapshot_edge"
