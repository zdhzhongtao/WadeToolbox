"""缠论因果确认日无未来函数校验（滚动前缀重算）。

对每个信号：
1. 本工程因果确认日 confirm_date 当日前缀跑完整引擎，1类点应已确认
   （strength>=0.7），2类点应已出现；
2. confirm_date 前一交易日前缀，1类点不得已确认（strength<0.7），
   2类点不得已出现；
3. 端点日不得被当作可成交日（confirm_date > endpoint_date）。

注意：笔延伸/重绘会使“最终结构几何日”晚于实时首次确认日，因此这里
以滚动前缀为准；几何日仅作对照。
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bt.config import Config  # noqa: E402
from bt.data import load_panel  # noqa: E402
from bt import chanlun as cl  # noqa: E402


def full_prefix_state(df, pos: int, kind: str, endpoint: str):
    sub = df.iloc[:pos + 1]
    if len(sub) < 80:
        return None
    res = cl.analyze(cl.from_records(cl.df_to_records(sub)),
                     {"stroke_min_merged_bars": 4})
    for s in res.signals:
        if s.kind == kind and str(s.dt) == endpoint:
            return s
    return None


def main(n_codes: int = 2, max_signals: int = 60):
    cfg = Config.load()
    cfg.raw["data"]["smoke_codes"] = 40
    panel = load_panel(cfg, smoke=True)
    codes = panel.codes()[:n_codes]
    checked = 0
    failures = []
    for code in codes:
        df = panel.get(code)
        rows = cl.analyze_code(
            code, df, {"stroke_min_merged_bars": 4},
            causal_confirm=True)
        done = 0
        for sig in rows:
            if not sig["confirmed"] or not sig["confirm_date"]:
                continue
            if done >= max_signals:
                break
            confirm = sig["confirm_date"]
            endpoint = sig["endpoint_date"]
            idx = df.index.get_loc(confirm)
            # 3) 确认日严格晚于端点日（同日右侧K线收盘才确认，次日才成交）
            if confirm <= endpoint:
                failures.append((code, sig["kind"], endpoint, confirm,
                                 "confirm not after endpoint"))
                continue
            at = full_prefix_state(df, idx, sig["kind"], endpoint)
            if at is None:
                failures.append((code, sig["kind"], endpoint, confirm,
                                 "missing at confirm prefix"))
                continue
            is_turn = sig["kind"] in ("buy1", "sell1")
            if is_turn and float(at.strength) < 0.7:
                failures.append((code, sig["kind"], endpoint, confirm,
                                f"not confirmed at confirm: {at.strength}"))
            if idx > 0:
                prev = full_prefix_state(df, idx - 1, sig["kind"], endpoint)
                if prev is not None:
                    if is_turn and float(prev.strength) >= 0.7:
                        failures.append((code, sig["kind"], endpoint, confirm,
                                         "already confirmed one bar before"))
                    if not is_turn:
                        failures.append((code, sig["kind"], endpoint, confirm,
                                         "2-class already present one bar before"))
            checked += 1
            done += 1
    print(f"checked {checked} causal-confirmed signals across {len(codes)} codes")
    if failures:
        print("FAILURES:")
        for f in failures[:20]:
            print(" ", f)
        sys.exit(1)
    print("ALL CAUSAL CONFIRM DATES MATCH FULL PREFIX RECOMPUTE")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 2,
         int(sys.argv[2]) if len(sys.argv) > 2 else 60)
