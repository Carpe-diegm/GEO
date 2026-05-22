import random
from dataclasses import dataclass
from typing import Callable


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


def _winner(session: Session) -> tuple[str | None, float, float | None]:
    if session.t_eligible and session.i_eligible:
        if session.t_alpha >= session.i_alpha:
            winner, winner_alpha, runner_up_alpha = "TELECOM", session.t_alpha, session.i_alpha
        else:
            winner, winner_alpha, runner_up_alpha = "IT", session.i_alpha, session.t_alpha
        return winner, winner_alpha, abs(winner_alpha - runner_up_alpha)

    if session.t_eligible:
        return "TELECOM", session.t_alpha, None

    if session.i_eligible:
        return "IT", session.i_alpha, None

    return None, 0.0, None


def _empty_bucket() -> dict:
    return {
        "sessions": 0,
        "contentions": 0,
        "suppressions": 0,
        "assignments": 0,
        "captured_alpha": 0.0,
        "forgone_alpha": 0.0,
        "slippage_saved": 0.0,
        "net_tradeoff": 0.0,
    }


def _evaluate_policy(
    sessions: list[Session],
    policy_name: str,
    should_suppress: Callable[[Session, float | None], bool],
) -> dict:
    total = _empty_bucket()
    by_regime = {"NORMAL": _empty_bucket(), "VOLATILE": _empty_bucket()}

    for session in sessions:
        winner, winner_alpha, alpha_gap = _winner(session)
        both_eligible = session.t_eligible and session.i_eligible
        suppressed = bool(
            both_eligible
            and alpha_gap is not None
            and should_suppress(session, alpha_gap)
        )
        would_expand_without_suppression = bool(winner and session.intent_sector == winner)
        expanded = bool(would_expand_without_suppression and not suppressed)

        captured_alpha = winner_alpha if expanded else 0.0
        forgone_alpha = winner_alpha if suppressed and would_expand_without_suppression else 0.0
        slippage_saved = (
            session.slot_slippage_cost if suppressed and would_expand_without_suppression else 0.0
        )

        for bucket in (total, by_regime[session.regime]):
            bucket["sessions"] += 1
            bucket["contentions"] += int(both_eligible)
            bucket["suppressions"] += int(suppressed)
            bucket["assignments"] += int(expanded)
            bucket["captured_alpha"] += captured_alpha
            bucket["forgone_alpha"] += forgone_alpha
            bucket["slippage_saved"] += slippage_saved
            bucket["net_tradeoff"] += slippage_saved - forgone_alpha

    for bucket in [total, *by_regime.values()]:
        bucket["alpha_per_slot"] = (
            bucket["captured_alpha"] / bucket["assignments"]
            if bucket["assignments"]
            else 0.0
        )

    return {"policy": policy_name, "total": total, "by_regime": by_regime}


def run_conditional_suppression_audit() -> None:
    sessions = _generate_sessions()
    policies = []

    for threshold in THRESHOLDS_BPS:
        label = "OFF" if threshold == 0.0 else f"GLOBAL {threshold:.2f}"
        policies.append(
            _evaluate_policy(
                sessions,
                label,
                lambda _session, gap, threshold=threshold: gap < threshold,
            )
        )

    for threshold in THRESHOLDS_BPS[1:]:
        policies.append(
            _evaluate_policy(
                sessions,
                f"VOL_ONLY {threshold:.2f}",
                lambda session, gap, threshold=threshold: (
                    session.regime == "VOLATILE" and gap < threshold
                ),
            )
        )

    for threshold in THRESHOLDS_BPS[1:]:
        policies.append(
            _evaluate_policy(
                sessions,
                f"NORM_ONLY {threshold:.2f}",
                lambda session, gap, threshold=threshold: (
                    session.regime == "NORMAL" and gap < threshold
                ),
            )
        )

    baseline = policies[0]["total"]
    current = next(policy for policy in policies if policy["policy"] == "GLOBAL 0.50")
    volatile_010 = next(policy for policy in policies if policy["policy"] == "VOL_ONLY 0.10")
    global_010 = next(policy for policy in policies if policy["policy"] == "GLOBAL 0.10")

    print("\n### Phase 16F Conditional Suppression Audit (100 Sessions)")
    print("| Policy        | Suppressions | Assignments | Total Alpha | Alpha/Slot | Net Tradeoff | Alpha vs OFF |")
    print("| ------------- | ------------ | ----------- | ----------- | ---------- | ------------ | ------------ |")

    focus_names = {"OFF"}
    focus_names.update(f"GLOBAL {threshold:.2f}" for threshold in THRESHOLDS_BPS[1:])
    focus_names.update(f"VOL_ONLY {threshold:.2f}" for threshold in THRESHOLDS_BPS[1:])

    for policy in [p for p in policies if p["policy"] in focus_names]:
        row = policy["total"]
        alpha_delta = row["captured_alpha"] - baseline["captured_alpha"]
        print(
            f"| {policy['policy']:<13} | {row['suppressions']:<12} | "
            f"{row['assignments']:<11} | {row['captured_alpha']:<11.2f} | "
            f"{row['alpha_per_slot']:<10.2f} | {row['net_tradeoff']:<12.2f} | "
            f"{alpha_delta:<12.2f} |"
        )

    print("\n| Global Threshold | NORMAL Supp | NORMAL Net | VOLATILE Supp | VOLATILE Net |")
    print("| ---------------- | ----------- | ---------- | ------------- | ------------ |")
    for threshold in THRESHOLDS_BPS:
        policy_name = "OFF" if threshold == 0.0 else f"GLOBAL {threshold:.2f}"
        policy = next(item for item in policies if item["policy"] == policy_name)
        normal = policy["by_regime"]["NORMAL"]
        volatile = policy["by_regime"]["VOLATILE"]
        threshold_label = "OFF" if threshold == 0.0 else f"{threshold:.2f} bps"
        print(
            f"| {threshold_label:<16} | {normal['suppressions']:<11} | "
            f"{normal['net_tradeoff']:<10.2f} | {volatile['suppressions']:<13} | "
            f"{volatile['net_tradeoff']:<12.2f} |"
        )

    print("\n| Policy        | Regime   | Suppressions | Alpha | Alpha/Slot | Net |")
    print("| ------------- | -------- | ------------ | ----- | ---------- | --- |")
    for policy in [current, global_010, volatile_010]:
        for regime in ["NORMAL", "VOLATILE"]:
            row = policy["by_regime"][regime]
            print(
                f"| {policy['policy']:<13} | {regime:<8} | {row['suppressions']:<12} | "
                f"{row['captured_alpha']:<5.2f} | {row['alpha_per_slot']:<10.2f} | "
                f"{row['net_tradeoff']:<5.2f} |"
            )

    positive_policies = [policy for policy in policies if policy["policy"] != "OFF"]
    best_positive = max(positive_policies, key=lambda policy: policy["total"]["net_tradeoff"])
    best_overall = max(policies, key=lambda policy: policy["total"]["net_tradeoff"])

    print(
        "\nPolicy read: "
        f"{volatile_010['policy']} vs {global_010['policy']} => "
        f"{volatile_010['total']['net_tradeoff']:.2f} bps vs "
        f"{global_010['total']['net_tradeoff']:.2f} bps net tradeoff."
    )
    print(
        f"Best positive suppression policy: {best_positive['policy']} "
        f"({best_positive['total']['net_tradeoff']:.2f} bps net)."
    )
    print(
        f"Best overall policy: {best_overall['policy']} "
        f"({best_overall['total']['net_tradeoff']:.2f} bps net)."
    )


if __name__ == "__main__":
    run_conditional_suppression_audit()
