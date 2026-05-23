# Expected TLC Output (GDCT-DL)

## Property Checked
[]Convergence

---

## Result

✔ Model checked successfully  
✔ No invariant violations found  

---

## State Space Summary

- States explored: finite (bounded by Events × Replicas permutations)
- Deadlocks: none
- Invariant violations: none

---

## Interpretation

Despite:
- message reordering
- delivery nondeterminism
- duplicated transmissions
- delayed gossip propagation

All replicas converge to identical CRDT state.

---

## Conclusion

GDCT-DL satisfies global convergence under adversarial scheduling in all reachable states of the bounded model.
