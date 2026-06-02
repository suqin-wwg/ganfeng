#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
从 K 线自动计算缠论关键位，并写回 config.json。

用法:
  python3 update_levels.py              # 预览计算结果
  python3 update_levels.py --write      # 写入 config.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
CONFIG_PATH = SCRIPT_DIR / "config.json"

from ganfeng_chan_monitor import (  # noqa: E402
    LOOKBACK_DAYS,
    apply_live_levels,
    compute_levels,
    load_config,
)


def format_report(cfg: dict, levels: dict) -> str:
    m = levels.get("_meta", {})
    lines = [
        f"标的: {cfg.get('stock_name')} ({cfg.get('stock_code')})",
        f"计算时现价: {m.get('price', '?')}",
        f"近{LOOKBACK_DAYS}日高低: {m.get('swing_low_20d')} ~ {m.get('swing_high_20d')}",
        f"更新时间: {m.get('updated_at', '')}",
        "",
        "── 新关键位 ──",
        f"  止损线        ≤ {levels['stop_loss']:.2f}",
        f"  强支撑        {levels['strong_support']:.2f}",
        f"  支撑区        {levels['support_zone'][0]:.2f} ~ {levels['support_zone'][1]:.2f}",
        f"  30分中枢      {levels['pivot_low_30m']:.2f} ~ {levels['pivot_high_30m']:.2f}",
        f"  60分中枢      {levels['pivot_low_60m']:.2f} ~ {levels['pivot_high_60m']:.2f}",
        f"  压力位        " + " / ".join(f"{r:.2f}" for r in levels["resistance"]),
        f"  日线参考高    {levels['daily_high_ref']:.2f}",
    ]
    old = cfg.get("levels", {})
    if old:
        lines += [
            "",
            "── 原 config（对比）──",
            f"  止损 {old.get('stop_loss')}  强支撑 {old.get('strong_support')}",
            f"  支撑区 {old.get('support_zone')}  30分 {old.get('pivot_low_30m')}~{old.get('pivot_high_30m')}",
        ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="从 K 线更新 config.json 关键位")
    parser.add_argument("--write", action="store_true", help="写入 config.json")
    args = parser.parse_args()

    cfg = load_config()
    levels = compute_levels(cfg["secid"])

    print(format_report(cfg, levels))

    if not args.write:
        print("\n（预览模式，未写入。确认后执行: python3 update_levels.py --write）")
        return

    cfg = apply_live_levels(cfg)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.write("\n")

    print(f"\n已写入 {CONFIG_PATH}")


if __name__ == "__main__":
    main()
