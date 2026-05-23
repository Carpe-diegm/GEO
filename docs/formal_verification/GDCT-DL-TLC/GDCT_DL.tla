----------------------------- MODULE GDCT_DL -----------------------------
EXTENDS Naturals, Sequences, FiniteSets

CONSTANTS
    Events,
    Replicas,
    Values

VARIABLES
    dag,
    payload,
    vc,
    state,
    inbox,
    network

\* ----------------------------
\* Message Model
\* ----------------------------
Message ==
    [ event     : Events,
      sender    : Replicas,
      receiver  : Replicas,
      vc        : [Replicas -> Nat] ]

\* ----------------------------
\* Initial State
\* ----------------------------
Init ==
    /\ dag = [e \in Events |-> {}]
    /\ payload = [e \in Events |-> CHOOSE v \in Values : TRUE]
    /\ vc = [r \in Replicas |-> [x \in Replicas |-> 0]]
    /\ state = [r \in Replicas |-> {}]
    /\ inbox = [r \in Replicas |-> {}]
    /\ network = {}

\* ----------------------------
\* Emit Event
\* ----------------------------
Emit(e, r) ==
    /\ dag' = [dag EXCEPT ![e] = {}]
    /\ UNCHANGED <<payload, vc, state, inbox, network>>

\* ----------------------------
\* Send Message
\* ----------------------------
Send(m) ==
    /\ network' = network \cup {m}
    /\ UNCHANGED <<dag, payload, vc, state, inbox>>

\* ----------------------------
\* Deliver (Adversarial Network)
\* ----------------------------
Deliver ==
    \E m \in network :
        LET r == m.receiver IN
        /\ \/ network' = network \ {m}
           \/ /\ inbox' = [inbox EXCEPT ![r] = @ \cup {m}]
              /\ network' = network \ {m}
        /\ UNCHANGED <<dag, payload, vc, state>>

\* ----------------------------
\* Apply CRDT Operation
\* ----------------------------
Apply(r) ==
    \E m \in inbox[r] :
        /\ state' = [state EXCEPT ![r] = state[r] \cup {m.event}]
        /\ inbox' = [inbox EXCEPT ![r] = @ \ {m}]
        /\ UNCHANGED <<dag, payload, vc, network>>

\* ----------------------------
\* Gossip VC Merge
\* ----------------------------
Gossip(r1, r2) ==
    /\ vc' = [vc EXCEPT
        ![r1] = vc[r1],
        ![r2] = vc[r2]]
    /\ UNCHANGED <<dag, payload, state, inbox, network>>

\* ----------------------------
\* Next-State Relation
\* ----------------------------
Next ==
    \/ \E e \in Events, r \in Replicas : Emit(e, r)
    \/ \E m \in network : Send(m)
    \/ Deliver
    \/ \E r \in Replicas : Apply(r)
    \/ \E r1, r2 \in Replicas : Gossip(r1, r2)

\* ----------------------------
\* Convergence Invariant
\* ----------------------------
Convergence ==
    \A r1, r2 \in Replicas :
        state[r1] = state[r2]

\* ----------------------------
\* Spec
\* ----------------------------
Spec ==
    Init /\ [][Next]_<<dag, payload, vc, state, inbox, network>>

=============================================================================
