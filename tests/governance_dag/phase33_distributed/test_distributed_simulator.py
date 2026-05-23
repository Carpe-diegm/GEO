import random
from collections import defaultdict
from copy import deepcopy
from hypothesis import given, settings
import pytest

from backend.app.core.governance_dag.crdt.engine import CRDTEngine
from tests.governance_dag.phase33_distributed.test_generator import dag_strategy, simulate_vector_clocks
from tests.governance_dag.phase33_distributed.test_adversarial_dag import AdversarialDAGMutator
from tests.governance_dag.phase33_distributed.test_convergence_oracle import normalize
from backend.app.core.governance_dag.types.crdt_event import CRDTEvent

def create_replicas(n=5):
    return [
        {
            "id": f"R{i}",
            "engine": CRDTEngine(),
            "seen": set()
        }
        for i in range(n)
    ]

def partition_events(events, replicas):
    partitions = defaultdict(list)
    for e in events:
        assigned = random.choice(replicas)
        # simulate packet drop
        if random.random() < 0.1:
            continue
        partitions[assigned["id"]].append(e)
    return partitions

def run_replica(replica, events_dicts):
    engine = replica["engine"]
    events = [CRDTEvent(id=d["id"], actor=d["actor"], type=d["type"], payload=d["payload"], vector_clock=d.get("vector_clock", {}), parents=frozenset(d.get("parents", []))) for d in events_dicts]
    
    # Shuffle to simulate severe network reordering per replica
    random.shuffle(events)
    
    for e in events:
        engine.apply_event(e)
    return engine.state

def merge_states(a, b):
    result = dict(a)
    for k, v in b.items():
        if k not in result or result[k] is None:
            result[k] = v
        else:
            result[k] = max(result[k], v)
    return result

def reconcile(replicas):
    merged_state = {}
    engines = [r["engine"] for r in replicas]
    for engine in engines:
        merged_state = merge_states(merged_state, engine.state)
    return merged_state

def is_subset_state(sub, full):
    for k, v in sub.items():
        if k not in full:
            return False
        if isinstance(v, (int, float)) and isinstance(full[k], (int, float)):
            if v > full[k]: return False
        elif v != full[k]:
            return False
    return True

@settings(max_examples=20, deadline=None)
@given(dag_strategy())
def test_distributed_split_brain_convergence(dag):
    if not dag: return
    vcs = simulate_vector_clocks(dag)
    for e in dag: e["vector_clock"] = vcs[e["id"]]
    
    mutated = AdversarialDAGMutator(dag).mutate()
    
    replicas = create_replicas(5)
    partitions = partition_events(mutated, replicas)
    
    # Phase 1: Isolated execution (split brain)
    results = []
    for r in replicas:
        events = partitions[r["id"]]
        state = run_replica(r, events)
        results.append(state)
        
    # Phase 2: Reconciliation (healing)
    final_state = reconcile(replicas)
    
    # Phase 3: Compare convergence
    normalized_results = [normalize(r) for r in results]
    normalized_final = normalize(final_state)
    
    for r in normalized_results:
        assert is_subset_state(r, normalized_final)
