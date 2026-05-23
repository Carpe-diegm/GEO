import random
import heapq
from collections import defaultdict
from dataclasses import dataclass
from hypothesis import given, settings
import pytest

from backend.app.core.governance_dag.crdt.engine import CRDTEngine
from tests.governance_dag.phase33_distributed.test_generator import dag_strategy, simulate_vector_clocks
from tests.governance_dag.phase33_distributed.test_adversarial_dag import AdversarialDAGMutator
from tests.governance_dag.phase33_distributed.test_convergence_oracle import normalize
from backend.app.core.governance_dag.types.crdt_event import CRDTEvent

@dataclass
class Message:
    event: CRDTEvent
    sender: str
    receiver: str
    vector_clock: dict
    timestamp: float
    
    def __lt__(self, other):
        return self.timestamp < other.timestamp

class NetworkSimulator:
    def __init__(self):
        self.time = 0
        self.queue = []  # priority queue (delivery time)
        self.inbox = defaultdict(list)

    def send(self, message):
        if random.random() < 0.1:
            return  # drop packet

        delay = random.expovariate(1.0)
        delivery_time = self.time + delay
        heapq.heappush(self.queue, (delivery_time, message))

    def tick(self):
        self.time += 1
        while self.queue and self.queue[0][0] <= self.time:
            _, msg = heapq.heappop(self.queue)
            
            # Duplication attack
            if random.random() < 0.05:
                self.inbox[msg.receiver].append(msg)
                
            self.inbox[msg.receiver].append(msg)

@dataclass
class Replica:
    id: str
    engine: CRDTEngine
    vc: dict

def deliver_to_replica(replica, network):
    messages = network.inbox[replica.id]
    random.shuffle(messages)  # network reordering
    for msg in messages:
        replica.engine.apply_event(msg.event)
    network.inbox[replica.id] = []

def gossip(replica_a, replica_b):
    merged_vc = {}
    for k in set(replica_a.vc) | set(replica_b.vc):
        merged_vc[k] = max(replica_a.vc.get(k, 0), replica_b.vc.get(k, 0))
    replica_a.vc = merged_vc
    replica_b.vc = merged_vc

def run_network_simulation(events, replicas, steps=50):
    network = NetworkSimulator()
    for e in events:
        for r in replicas:
            network.send(Message(
                event=e,
                sender="global",
                receiver=r.id,
                vector_clock=e.vector_clock,
                timestamp=network.time
            ))

    for _ in range(steps):
        network.tick()
        for r in replicas:
            deliver_to_replica(r, network)
        
        # Gossip phase (causal repair)
        for i in range(len(replicas)):
            for j in range(i+1, len(replicas)):
                gossip(replicas[i], replicas[j])
    return replicas

@settings(max_examples=20, deadline=None)
@given(dag_strategy())
def test_network_convergence(dag):
    if not dag: return
    vcs = simulate_vector_clocks(dag)
    for e in dag: e["vector_clock"] = vcs[e["id"]]

    mutated = AdversarialDAGMutator(dag).mutate()
    events = [CRDTEvent(id=d["id"], actor=d["actor"], type=d["type"], payload=d["payload"], vector_clock=d.get("vector_clock", {}), parents=frozenset(d.get("parents", []))) for d in mutated]
    
    replicas = [Replica(id=f"R{i}", engine=CRDTEngine(), vc={}) for i in range(5)]
    replicas = run_network_simulation(events, replicas, steps=50)

    states = [normalize(r.engine.state) for r in replicas]
    
    # Eventual consistency requirement
    assert len(set(map(str, states))) == 1
