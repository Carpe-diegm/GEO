from typing import Dict, Any

class OpAlgebra:
    """
    Deterministic CRDT operation semantics.
    This is the ONLY place state transitions are defined.
    """
    @staticmethod
    def apply(op: Dict[str, Any], state: Dict[str, Any]) -> Dict[str, Any]:
        op_type = op.get("type")
        payload = op.get("payload", {})

        new_state = dict(state)

        if op_type == "CREATE":
            k, v = payload.get("key"), payload.get("value")
            if k not in new_state and k is not None:
                new_state[k] = v

        elif op_type == "UPDATE":
            k = payload.get("key")
            fn = payload.get("fn")

            if k in new_state and new_state[k] is not None:
                if fn == "inc":
                    new_state[k] += 1
                elif fn == "dec":
                    new_state[k] -= 1

        elif op_type == "DELETE":
            k = payload.get("key")
            if k is not None:
                new_state[k] = None  # tombstone semantics

        elif op_type == "MERGE":
            delta = payload.get("delta", {})
            for k, v in delta.items():
                if k not in new_state or new_state[k] is None:
                    new_state[k] = v
                else:
                    new_state[k] = max(new_state[k], v)

        elif op_type == "NOOP":
            pass

        return new_state
