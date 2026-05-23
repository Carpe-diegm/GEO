from typing import List, Dict, Any
from backend.app.core.governance_dag.types.crdt_event import CRDTEvent
from backend.app.core.governance_dag.crdt.op_algebra import OpAlgebra

class CRDTEngine:
    """
    Causal execution engine for Governance DAG.
    Ensures convergence under causal ordering constraints.
    """
    def __init__(self):
        self.state: Dict[str, Any] = {}
        self.applied = set()

    def topo_sort(self, events: List[CRDTEvent]) -> List[CRDTEvent]:
        graph = {e.id: set(e.parents) for e in events}
        id_map = {e.id: e for e in events}

        result = []
        visited = set()

        def visit(eid):
            if eid in visited:
                return
            visited.add(eid)

            for p in graph.get(eid, []):
                if p in id_map:
                    visit(p)

            result.append(id_map[eid])

        for e in events:
            visit(e.id)

        return result

    def apply_event(self, event: CRDTEvent):
        if event.id in self.applied:
            return

        self.state = OpAlgebra.apply(
            {
                "type": event.type,
                "payload": event.payload,
            },
            self.state
        )

        self.applied.add(event.id)

    def replay(self, events: List[CRDTEvent]) -> Dict[str, Any]:
        ordered = self.topo_sort(events)

        for e in ordered:
            self.apply_event(e)

        return self.state
