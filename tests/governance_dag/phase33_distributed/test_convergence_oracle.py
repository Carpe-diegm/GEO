import pytest
from hypothesis import given, settings
from itertools import permutations
from copy import deepcopy

from backend.app.core.governance_dag.crdt.engine import CRDTEngine
from tests.governance_dag.phase33_distributed.test_generator import dag_strategy, simulate_vector_clocks
from tests.governance_dag.phase33_distributed.test_adversarial_dag import AdversarialDAGMutator
from backend.app.core.governance_dag.types.crdt_event import CRDTEvent

def normalize(state):
    """
    Converts state into canonical form:
    - removes ordering artifacts
    - sorts keys
    - removes tombstone noise
    """
    if not isinstance(state, dict):
        return state

    return {
        k: normalize(v)
        for k, v in sorted(state.items())
        if v is not None
    }

def run_engine(events_dicts):
    engine = CRDTEngine()
    events = [CRDTEvent(id=d["id"], actor=d["actor"], type=d["type"], payload=d["payload"], vector_clock=d.get("vector_clock", {}), parents=frozenset(d.get("parents", []))) for d in events_dicts]
    return engine.replay(events)

@settings(max_examples=20, deadline=None)
@given(dag_strategy())
def test_gdct_dl_convergence(dag):
    if not dag: return
    vcs = simulate_vector_clocks(dag)
    for e in dag: e["vector_clock"] = vcs[e["id"]]

    mutated = AdversarialDAGMutator(dag).mutate()

    # limit permutations to avoid explosive computation
    traces = list(permutations(mutated))
    results = []

    for trace in traces[:20]:
        state = run_engine(list(trace))
        results.append(normalize(state))

    if not results: return
    first = results[0]
    for r in results:
        assert r == first, "Convergence violation detected under GDCT-DL"

def valid_linearizations(events):
    id_map = {e["id"]: e for e in events}

    def valid(order):
        seen = set()
        for e in order:
            if not set(e["parents"]).issubset(seen):
                return False
            seen.add(e["id"])
        return True

    for p in permutations(events):
        if valid(p):
            yield p

@settings(max_examples=20, deadline=None)
@given(dag_strategy())
def test_causal_convergence_only(dag):
    if not dag: return
    vcs = simulate_vector_clocks(dag)
    for e in dag: e["vector_clock"] = vcs[e["id"]]
    mutated = AdversarialDAGMutator(dag).mutate()

    results = []
    # Truncate to avoid extremely long test runs
    for i, trace in enumerate(valid_linearizations(mutated)):
        if i > 20: break
        state = run_engine(list(trace))
        results.append(normalize(state))

    if results:
        assert len(set(str(r) for r in results)) == 1

@settings(max_examples=20, deadline=None)
@given(dag_strategy())
def test_byzantine_resilience(dag):
    if not dag: return
    vcs = simulate_vector_clocks(dag)
    for e in dag: e["vector_clock"] = vcs[e["id"]]
    mutated = AdversarialDAGMutator(dag).mutate()

    baseline = normalize(run_engine(dag))
    chaotic = normalize(run_engine(mutated))
    assert baseline == chaotic
