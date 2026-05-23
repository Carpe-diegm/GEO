from hypothesis import strategies as st

@st.composite
def event_strategy(draw):
    actor = draw(st.sampled_from(["A", "B", "C", "D"]))
    op_type = draw(st.sampled_from(["CREATE", "UPDATE", "DELETE", "MERGE", "NOOP"]))
    key = draw(st.text(min_size=1, max_size=3))
    value = draw(st.integers(-100, 100))

    if op_type == "CREATE": payload = {"key": key, "value": value}
    elif op_type == "UPDATE": payload = {"key": key, "fn": "inc"}
    elif op_type == "DELETE": payload = {"key": key}
    elif op_type == "MERGE": payload = {"delta": {key: value}}
    else: payload = {}

    return {"actor": actor, "type": op_type, "payload": payload}

@st.composite
def dag_strategy(draw):
    events = draw(st.lists(event_strategy(), min_size=1, max_size=10))
    dag = []
    for i, e in enumerate(events):
        parents_indices = draw(st.lists(st.integers(min_value=0, max_value=max(0, i-1)), max_size=min(i, 3))) if i > 0 else []
        dag.append({
            **e,
            "id": str(i),
            "parents": [str(p) for p in parents_indices]
        })
    return dag

def simulate_vector_clocks(dag):
    vc = {e["id"]: {} for e in dag}
    for e in dag:
        actor = e["actor"]
        vc[e["id"]][actor] = vc[e["id"]].get(actor, 0) + 1
        for p in e["parents"]:
            if p in vc:
                for k, v in vc[p].items():
                    vc[e["id"]][k] = max(vc[e["id"]].get(k, 0), v)
    return vc
