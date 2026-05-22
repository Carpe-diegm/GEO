import random
from dataclasses import dataclass


SESSION_COUNT = 100
RANDOM_SEED = 1604
THRESHOLDS_BPS = [0.00, 0.10, 0.20, 0.30, 0.40, 0.50]


@dataclass(frozen=True)
class Session:
    intent_sector: str
    regime: str
    t_eligible: bool
    i_eligible: bool
    t_alpha: float
    i_alpha: float
    slot_slippage_cost: float


def _scenario() -> tuple[str, bool, bool, float, float]:
    scenario = random.choices(
        ["LOW_GAP", "MEDIUM_GAP", "HIGH_GAP", "SINGLE"],
        weights=[0.35, 0.20, 0.25, 0.20],
    )[0]

    if scenario == "LOW_GAP":
        t_alpha = random.uniform(2.0, 4.0)
        i_alpha = max(0.0, t_alpha + random.uniform(-0.45, 0.45))
        return scenario, True, True, t_alpha, i_alpha

    if scenario == "MEDIUM_GAP":
        t_alpha = random.uniform(2.0, 5.0)
        i_alpha = t_alpha + random.choice(
            [random.uniform(0.55, 1.5), random.uniform(-1.5, -0.55)]
        )
        return scenario, True, True, t_alpha, max(0.0, i_alpha)

    if scenario == "HIGH_GAP":
        t_alpha = random.uniform(2.0, 5.0)
        i_alpha = t_alpha + random.choice(
            [random.uniform(1.6, 3.5), random.uniform(-3.5, -1.6)]
        )
        return scenario, True, True, t_alpha, max(0.0, i_alpha)

    t_eligible = random.random() < 0.5
    i_eligible = not t_eligible
    t_alpha = random.uniform(2.0, 6.0) if t_eligible else 0.0
    i_alpha = random.uniform(2.0, 6.0) if i_eligible else 0.0
    return scenario, t_eligible, i_eligible, t_alpha, i_alpha


def _slippage_cost(regime: str) -> float:
    if regime == "VOLATILE":
        return random.uniform(1.4, 2.8)
    return random.uniform(0.7, 1.6)


def _generate_sessions() -> list[Session]:
    random.seed(RANDOM_SEED)
    sessions = []

    for _ in range(SESSION_COUNT):
        intent_sector = random.choice(["TELECOM", "IT"])
        regime = random.choices(["NORMAL", "VOLATILE"], weights=[0.72, 0.28])[0]
        _, t_eligible, i_eligible, t_alpha, i_alpha = _scenario()

        sessions.append(
            Session(
                intent_sector=intent_sector,
                regime=regime,
                t_eligible=t_eligible,
                i_eligible=i_eligible,
                t_alpha=t_alpha,
                i_alpha=i_alpha,
                slot_slippage_cost=_slippage_cost(regime),
            )
        )

    return sessions


def _winner(session: Session) -> tuple[str | None, float, float, float | None]:
    if session.t_eligible and session.i_eligible:
        if session.t_alpha >= session.i_alpha:
            winner, winner_alpha, runner_up_alpha = "TELECOM", session.t_alpha, session.i_alpha
        else:
            winner, winner_alpha, runner_up_alpha = "IT", session.i_alpha, session.t_alpha
        return winner, winner_alpha, runner_up_alpha, abs(winner_alpha - runner_up_alpha)

    if session.t_eligible:
        return "TELECOM", session.t_alpha, 0.0, None

    if session.i_eligible:
        return "IT", session.i_alpha, 0.0, None

    return None, 0.0, 0.0, None


def _evaluate_threshold(sessions: list[Session], threshold_bps: float) -> dict:
    total = {
        "contentions": 0,
        "suppressions": 0,
        "assignments": 0,
        "captured_alpha": 0.0,
        "forgone_alpha": 0.0,
        "slippage_saved": 0.0,
        "net_tradeoff": 0.0,
    }

    for session in sessions:
        winner, winner_alpha, _, alpha_gap = _winner(session)
        both_eligible = session.t_eligible and session.i_eligible
        suppressed = bool(both_eligible and alpha_gap is not None and alpha_gap < threshold_bps)
        would_expand_without_suppression = bool(winner and session.intent_sector == winner)
        expanded = bool(would_expand_without_suppression and not suppressed)

        captured_alpha = winner_alpha if expanded else 0.0
        forgone_alpha = winner_alpha if suppressed and would_expand_without_suppression else 0.0
        slippage_saved = (
            session.slot_slippage_cost if suppressed and would_expand_without_suppression else 0.0
        )

        total["contentions"] += int(both_eligible)
        total["suppressions"] += int(suppressed)
        total["assignments"] += int(expanded)
        total["captured_alpha"] += captured_alpha
        total["forgone_alpha"] += forgone_alpha
        total["slippage_saved"] += slippage_saved
        total["net_tradeoff"] += slippage_saved - forgone_alpha

    total["alpha_per_slot"] = (
        total["captured_alpha"] / total["assignments"] if total["assignments"] else 0.0
    )
    return total


def run_threshold_sweep() -> None:
    sessions = _generate_sessions()
    rows = [(threshold, _evaluate_threshold(sessions, threshold)) for threshold in THRESHOLDS_BPS]
    baseline = rows[-1][1]

    print("\n### Phase 16E Suppression Threshold Sweep (100 Sessions)")
    print(f"| Threshold | Suppressions | Assignments | Total Alpha | Alpha/Slot | Net Tradeoff | Alpha vs 0.50 |")
    print(f"| --------- | ------------ | ----------- | ----------- | ---------- | ------------ | ------------- |")

    for threshold, row in rows:
        threshold_label = "OFF" if threshold == 0.0 else f"{threshold:>4.2f} bps"
        alpha_delta = row["captured_alpha"] - baseline["captured_alpha"]
        print(
            f"| {threshold_label:>9} | {row['suppressions']:<12} | "
            f"{row['assignments']:<11} | {row['captured_alpha']:<11.2f} | "
            f"{row['alpha_per_slot']:<10.2f} | {row['net_tradeoff']:<12.2f} | "
            f"{alpha_delta:<13.2f} |"
        )

    best_threshold, best_row = max(rows, key=lambda item: item[1]["net_tradeoff"])
    print(
        "\nPolicy read: "
        f"{best_threshold:.2f} bps has the best net tradeoff in this deterministic sweep "
        f"({best_row['net_tradeoff']:.2f} bps)."
    )


if __name__ == "__main__":
    run_threshold_sweep()
