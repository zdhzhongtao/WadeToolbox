"""Walk-forward 参数稳健性门槛与参数衰减检查。

这些阈值只用于离线研究报告：它们不是收益预测、自动采纳规则或实盘指令。
样本不足、负样本外收益、参数高频切换或近端收益衰减时，结果应明确标记为
不可直接采用，而不是通过调阈值制造“稳健”结论。
"""

from __future__ import annotations

from typing import Any, Optional, Sequence

DEFAULT_MIN_FOLDS = 6
DEFAULT_MIN_POSITIVE_FOLD_RATIO = 0.5
DEFAULT_MAX_PARAMETER_CHANGE_RATE = 0.75
DEFAULT_DECAY_WINDOW_FOLDS = 3
DEFAULT_RETURN_DECAY_RATIO = 0.5


def _number(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result == result and abs(result) != float("inf") else None


def _mean(values: Sequence[float]) -> Optional[float]:
    if not values:
        return None
    return round(sum(values) / len(values), 6)


def assess_walk_forward_stability(
    folds: Sequence[dict[str, Any]],
    *,
    min_folds: int = DEFAULT_MIN_FOLDS,
    min_positive_fold_ratio: float = DEFAULT_MIN_POSITIVE_FOLD_RATIO,
    max_parameter_change_rate: float = DEFAULT_MAX_PARAMETER_CHANGE_RATE,
    decay_window_folds: int = DEFAULT_DECAY_WINDOW_FOLDS,
    return_decay_ratio: float = DEFAULT_RETURN_DECAY_RATIO,
) -> dict[str, Any]:
    """根据已完成 OOS 折计算稳健性状态、参数切换和近端衰减。

    输入每行至少包含 ``selected``、``oos_total_return``；参数指纹字段为
    ``param_fingerprint``。未选参或缺少 OOS 收益的折不计入收益门槛。
    """
    if min_folds < 1:
        raise ValueError("min_folds 必须 >= 1")
    if not 0 <= min_positive_fold_ratio <= 1:
        raise ValueError("min_positive_fold_ratio 必须在 0~1 之间")
    if not 0 <= max_parameter_change_rate <= 1:
        raise ValueError("max_parameter_change_rate 必须在 0~1 之间")
    if decay_window_folds < 1:
        raise ValueError("decay_window_folds 必须 >= 1")
    if not 0 <= return_decay_ratio <= 1:
        raise ValueError("return_decay_ratio 必须在 0~1 之间")

    selected = [
        row for row in folds or []
        if row.get("selected") is True
        or (row.get("selected") in (1, "1", "true", "True"))
    ]
    evaluated = [
        row for row in selected
        if _number(row.get("oos_total_return")) is not None
    ]
    returns = [float(row["oos_total_return"]) for row in evaluated]
    positive = sum(value > 0 for value in returns)
    negative = sum(value < 0 for value in returns)
    positive_ratio = round(positive / len(returns), 6) if returns else None

    fingerprints = [
        str(row.get("param_fingerprint") or "")
        for row in evaluated
        if row.get("param_fingerprint")
    ]
    unique_fingerprints = len(set(fingerprints))
    unique_ratio = (
        round(unique_fingerprints / len(fingerprints), 6)
        if fingerprints else None
    )
    adjacent_changes = sum(
        1 for left, right in zip(fingerprints, fingerprints[1:])
        if left != right
    )
    adjacent_change_rate = (
        round(adjacent_changes / (len(fingerprints) - 1), 6)
        if len(fingerprints) > 1 else 0.0
    )

    window = min(int(decay_window_folds), len(evaluated))
    early_rows = evaluated[:window] if window else []
    late_rows = evaluated[-window:] if window else []
    early_returns = [
        value for row in early_rows
        if (value := _number(row.get("oos_total_return"))) is not None
    ]
    late_returns = [
        value for row in late_rows
        if (value := _number(row.get("oos_total_return"))) is not None
    ]
    early_avg = _mean(early_returns)
    late_avg = _mean(late_returns)
    decay_ratio: Optional[float] = None
    if early_avg is not None and late_avg is not None and early_avg > 0:
        decay_ratio = round(late_avg / early_avg, 6)

    early_sharpe = _mean([
        value for row in early_rows
        if (value := _number(row.get("oos_sharpe_rf0"))) is not None
    ])
    late_sharpe = _mean([
        value for row in late_rows
        if (value := _number(row.get("oos_sharpe_rf0"))) is not None
    ])

    blockers: list[str] = []
    warnings: list[str] = []

    if len(evaluated) < int(min_folds):
        blockers.append(
            f"可评估 OOS 折仅 {len(evaluated)} 个，少于最低 {int(min_folds)} 个，"
            "样本不足，不能作为稳健参数候选。"
        )

    if positive_ratio is not None and positive_ratio < float(min_positive_fold_ratio):
        blockers.append(
            f"正收益折占比 {positive_ratio:.1%} 低于门槛 "
            f"{float(min_positive_fold_ratio):.1%}，OOS 一致性不足。"
        )

    if adjacent_change_rate > float(max_parameter_change_rate):
        warnings.append(
            f"相邻折参数切换率 {adjacent_change_rate:.1%} 高于 "
            f"{float(max_parameter_change_rate):.1%}，参数选择可能对窗口高度敏感。"
        )

    if early_avg is not None and late_avg is not None:
        if early_avg > 0 and late_avg < 0:
            blockers.append(
                f"近端 {window} 折平均 OOS 收益为 {late_avg:.4%}，"
                f"而早期 {window} 折为 {early_avg:.4%}，出现收益衰减/反转。"
            )
        elif decay_ratio is not None and decay_ratio < float(return_decay_ratio):
            warnings.append(
                f"近端/早期平均 OOS 收益比值为 {decay_ratio:.2f}，低于 "
                f"{float(return_decay_ratio):.2f}，存在明显收益衰减。"
            )
        elif early_avg <= 0:
            warnings.append("早期窗口平均 OOS 收益已为非正，无法据此确认近端衰减。")

    if blockers:
        status = "not_ready" if len(evaluated) >= int(min_folds) else "insufficient_samples"
    elif warnings:
        status = "watch"
    else:
        status = "candidate"

    return {
        "status": status,
        "eligible_for_automatic_adoption": False,
        "human_confirmation_required": True,
        "thresholds": {
            "min_folds": int(min_folds),
            "min_positive_fold_ratio": float(min_positive_fold_ratio),
            "max_parameter_change_rate": float(max_parameter_change_rate),
            "decay_window_folds": int(decay_window_folds),
            "return_decay_ratio": float(return_decay_ratio),
        },
        "sample": {
            "selected_folds": len(selected),
            "evaluated_folds": len(evaluated),
            "positive_folds": positive,
            "negative_folds": negative,
            "positive_fold_ratio": positive_ratio,
        },
        "parameter_stability": {
            "unique_fingerprints": unique_fingerprints,
            "unique_fingerprint_ratio": unique_ratio,
            "adjacent_changes": adjacent_changes,
            "adjacent_change_rate": adjacent_change_rate,
        },
        "return_decay": {
            "window_folds": window,
            "early_average_return": early_avg,
            "late_average_return": late_avg,
            "late_to_early_return_ratio": decay_ratio,
            "early_average_sharpe": early_sharpe,
            "late_average_sharpe": late_sharpe,
        },
        "blockers": blockers,
        "warnings": warnings,
        "reasons": blockers + warnings,
        "disclaimer": (
            "该结果是历史样本外稳健性研究门槛，不代表未来收益；"
            "即使状态为 candidate，也仍需人工确认、容量/成本复核和小资金灰度。"
        ),
    }
