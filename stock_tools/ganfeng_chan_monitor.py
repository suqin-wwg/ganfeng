#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
赣锋锂业(002460) 缠论盘中监控 — 日志输出买卖价格指导

用法:
  python3 ganfeng_chan_monitor.py           # 交易时段循环监控
  python3 ganfeng_chan_monitor.py --once    # 检测一次
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, time as dtime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

try:
    import requests
except ImportError:
    print("请先安装: pip3 install requests")
    sys.exit(1)

SCRIPT_DIR = Path(__file__).resolve().parent
CONFIG_PATH = SCRIPT_DIR / "config.json"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"}


# ── 行情 ──────────────────────────────────────────────────


def _get(url: str, timeout: int = 12) -> dict:
    r = requests.get(url, headers=UA, timeout=timeout)
    r.raise_for_status()
    return r.json()


def fetch_realtime(secid: str) -> dict:
    url = (
        f"http://push2.eastmoney.com/api/qt/stock/get?"
        f"secid={secid}&fields=f43,f44,f45,f46,f57,f58,f60,f170"
    )
    d = _get(url)["data"]
    return {
        "price": d["f43"] / 100,
        "high": d["f44"] / 100,
        "low": d["f45"] / 100,
        "open": d["f46"] / 100,
        "code": d["f57"],
        "name": d["f58"],
        "prev_close": d["f60"] / 100,
        "pct": d["f170"] / 100,
    }


def fetch_klines(secid: str, klt: int, limit: int = 500) -> List[dict]:
    url = (
        f"http://push2his.eastmoney.com/api/qt/stock/kline/get?"
        f"secid={secid}&fields1=f1,f2,f3,f4,f5,f6"
        f"&fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61"
        f"&klt={klt}&fqt=1&end=20500101&lmt={limit}"
    )
    rows = []
    for line in _get(url).get("data", {}).get("klines") or []:
        p = line.split(",")
        rows.append(
            {
                "dt": p[0],
                "open": float(p[1]),
                "close": float(p[2]),
                "high": float(p[3]),
                "low": float(p[4]),
                "volume": float(p[5]),
            }
        )
    return rows


# ── 指标 / 缠论 ───────────────────────────────────────────


def ema(arr: List[float], span: int) -> List[float]:
    if not arr:
        return []
    out = [arr[0]]
    k = 2 / (span + 1)
    for i in range(1, len(arr)):
        out.append(arr[i] * k + out[-1] * (1 - k))
    return out


def calc_macd(rows: List[dict]) -> Tuple[List[float], List[float], List[float]]:
    c = [r["close"] for r in rows]
    dif = [a - b for a, b in zip(ema(c, 12), ema(c, 26))]
    dea = ema(dif, 9)
    return dif, dea, [2 * (d - e) for d, e in zip(dif, dea)]


def macd_snapshot(rows: List[dict]) -> dict:
    if len(rows) < 3:
        return {}
    dif, dea, bar = calc_macd(rows)
    i = -1
    cross = "空"
    if dif[i] > dea[i] and dif[i - 1] <= dea[i - 1]:
        cross = "金叉"
    elif dif[i] < dea[i] and dif[i - 1] >= dea[i - 1]:
        cross = "死叉"
    elif dif[i] > dea[i]:
        cross = "多"
    return {
        "dif": dif[i],
        "dea": dea[i],
        "bar": bar[i],
        "bar_prev": bar[i - 1],
        "cross": cross,
        "bar_shrink": abs(bar[i]) < abs(bar[i - 1]),
    }


def is_top(i: int, rows: List[dict]) -> bool:
    if i < 1 or i >= len(rows) - 1:
        return False
    h, h0, h1 = rows[i]["high"], rows[i - 1]["high"], rows[i + 1]["high"]
    return h >= h0 and h >= h1 and (h > h0 or h > h1)


def is_bottom(i: int, rows: List[dict]) -> bool:
    if i < 1 or i >= len(rows) - 1:
        return False
    l, l0, l1 = rows[i]["low"], rows[i - 1]["low"], rows[i + 1]["low"]
    return l <= l0 and l <= l1 and (l < l0 or l < l1)


def build_bi(rows: List[dict]) -> List[Tuple]:
    fs = []
    for i in range(1, len(rows) - 1):
        if is_top(i, rows):
            fs.append((i, rows[i]["dt"], rows[i]["high"], 1))
        if is_bottom(i, rows):
            fs.append((i, rows[i]["dt"], rows[i]["low"], -1))
    fs.sort(key=lambda x: x[0])
    if not fs:
        return []
    bi = [fs[0]]
    for f in fs[1:]:
        if f[3] == bi[-1][3]:
            if f[3] == 1 and f[2] >= bi[-1][2]:
                bi[-1] = f
            elif f[3] == -1 and f[2] <= bi[-1][2]:
                bi[-1] = f
        else:
            bi.append(f)
    return bi


def zhongshu(bi: List[Tuple], n: int = 8) -> Optional[Tuple[float, float]]:
    seg = bi[-n:] if len(bi) >= n else bi
    highs = [b[2] for b in seg if b[3] == 1]
    lows = [b[2] for b in seg if b[3] == -1]
    if not highs or not lows:
        return None
    zg, zd = min(highs), max(lows)
    return (zd, zg) if zg > zd else (min(lows), max(highs))


def check_bottom_fractal(rows: List[dict]) -> bool:
    if len(rows) < 3:
        return False
    a, b, c = rows[-3], rows[-2], rows[-1]
    return b["low"] <= a["low"] and b["low"] <= c["low"]


def check_top_fractal(rows: List[dict]) -> bool:
    if len(rows) < 3:
        return False
    a, b, c = rows[-3], rows[-2], rows[-1]
    return b["high"] >= a["high"] and b["high"] >= c["high"]


def nearest_level(price: float, levels: List[float], above: bool) -> Optional[float]:
    """above=True 取价格上方的最近关键位"""
    cands = [x for x in levels if (x >= price if above else x <= price)]
    if not cands:
        return None
    return min(cands) if above else max(cands)


def round2(x: float) -> float:
    return round(x, 2)


# ── 关键位自动计算（随行情更新）────────────────────────────

LOOKBACK_DAYS = 20
SWING_DAYS = 60


def _pivot_from_bi(
    bi: List[Tuple], fallback_low: float, fallback_high: float
) -> Tuple[float, float]:
    zs = zhongshu(bi, 6)
    if zs and zs[1] - zs[0] >= 0.35:
        return round2(zs[0]), round2(zs[1])
    tops = [b[2] for b in bi if b[3] == 1][-4:]
    bots = [b[2] for b in bi if b[3] == -1][-4:]
    if tops and bots:
        zd, zg = max(bots), min(tops)
        if zg > zd:
            return round2(zd), round2(zg)
    return round2(fallback_low), round2(fallback_high)


def _resistances_above(
    price: float, candidates: List[float], count: int = 3, max_pct: float = 0.12
) -> List[float]:
    cap = price * (1 + max_pct)
    xs = sorted(set(round2(x) for x in candidates if price + 0.08 < x <= cap))
    if len(xs) < count:
        xs = sorted(set(round2(x) for x in candidates if x > price + 0.08))[:count]
    if len(xs) >= count:
        return xs[:count]
    while len(xs) < count:
        base = xs[-1] if xs else price
        xs.append(round2(base + 1.0))
    return xs[:count]


def compute_levels(secid: str) -> dict:
    """从最新 K 线计算缠论关键位（含 _meta 元信息）。"""
    rt = fetch_realtime(secid)
    px = rt["price"]

    k15 = fetch_klines(secid, 15, 500)
    k30 = fetch_klines(secid, 30, 300)
    k60 = fetch_klines(secid, 60, 200)
    kday = fetch_klines(secid, 101, max(SWING_DAYS, 120))

    bi15 = build_bi(k15)
    bi30 = build_bi(k30)
    bi60 = build_bi(k60)

    recent = kday[-LOOKBACK_DAYS:] if len(kday) >= LOOKBACK_DAYS else kday
    swing_high = max(r["high"] for r in recent)
    swing_low = min(r["low"] for r in recent)
    daily_high_ref = max(
        r["high"] for r in (kday[-SWING_DAYS:] if len(kday) >= SWING_DAYS else kday)
    )

    p30_lo, p30_hi = _pivot_from_bi(bi30, swing_low, px + 1.5)
    if p30_hi - p30_lo < 0.35:
        p30_lo, p30_hi = _pivot_from_bi(bi15, swing_low, swing_high)

    p60_lo, p60_hi = _pivot_from_bi(bi60, p30_lo, p30_hi + 1.0)

    bi30_lows = [b[2] for b in bi30 if b[3] == -1]
    bi30_tops = [b[2] for b in bi30 if b[3] == 1]
    last_bi_low = bi30_lows[-1] if bi30_lows else swing_low
    last_bi_top = bi30_tops[-1] if bi30_tops else swing_high

    buffer = max(0.30, swing_low * 0.005)
    stop_loss = round2(swing_low - buffer)
    strong_support = round2(min(swing_low, last_bi_low))

    sup_hi = round2(max(p30_lo, strong_support + 0.50))
    if sup_hi <= strong_support:
        sup_hi = round2(strong_support + 0.80)
    support_zone = [strong_support, sup_hi]

    res_cands = [p30_hi, p30_lo, p60_hi, last_bi_top, rt["high"], swing_high]
    resistance = _resistances_above(px, res_cands)

    return {
        "stop_loss": stop_loss,
        "strong_support": strong_support,
        "support_zone": support_zone,
        "pivot_low_30m": p30_lo,
        "pivot_high_30m": p30_hi,
        "pivot_low_60m": p60_lo,
        "pivot_high_60m": p60_hi,
        "resistance": resistance,
        "daily_high_ref": round2(daily_high_ref),
        "_meta": {
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "price": round2(px),
            "swing_low_20d": round2(swing_low),
            "swing_high_20d": round2(swing_high),
        },
    }


def apply_live_levels(cfg: dict) -> dict:
    """用最新行情覆盖 cfg 中的 levels，供当次信号分析使用。"""
    raw = compute_levels(cfg["secid"])
    meta = raw.pop("_meta", {})
    out = dict(cfg)
    out["levels"] = raw
    out["levels_updated_at"] = meta.get("updated_at", "")
    return out


# ── 价格指导 ──────────────────────────────────────────────


@dataclass
class TradeAdvice:
    action: str  # 卖出 / 买入 / 观望 / 止损
    strength: str
    reason: str
    price: float
    # 卖出
    sell_lo: Optional[float] = None
    sell_hi: Optional[float] = None
    buy_back_lo: Optional[float] = None
    buy_back_hi: Optional[float] = None
    # 买入
    buy_lo: Optional[float] = None
    buy_hi: Optional[float] = None
    t_sell_target: Optional[float] = None
    # 通用
    stop_loss: Optional[float] = None
    signal_invalid: Optional[str] = None

    def key(self) -> str:
        return f"{self.action}|{self.reason[:36]}"

    def compact_signal(self) -> Optional[str]:
        """机器可读信号：买入 1 + 挂单区间，卖出/止损 0 + 挂单区间"""
        if self.action == "买入" and self.buy_lo is not None and self.buy_hi is not None:
            return f"1 {self.buy_lo:.2f}~{self.buy_hi:.2f}"
        if self.action in ("卖出", "止损") and self.sell_lo is not None and self.sell_hi is not None:
            return f"0 {self.sell_lo:.2f}~{self.sell_hi:.2f}"
        return None


class PriceGuide:
    """根据缠论关键位 + 现价，生成买卖挂单区间"""

    def __init__(self, cfg: dict):
        self.lv = cfg["levels"]

    def all_levels(self, ctx: "MarketContext") -> List[float]:
        lv = self.lv
        xs = [
            lv["stop_loss"],
            lv["strong_support"],
            lv["support_zone"][0],
            lv["support_zone"][1],
            lv["pivot_low_30m"],
            lv["pivot_high_30m"],
            lv["pivot_low_60m"],
            lv["pivot_high_60m"],
            *lv["resistance"],
        ]
        if ctx.zs30:
            xs.extend(ctx.zs30)
        if ctx.zs15:
            xs.extend(ctx.zs15)
        bots = [b[2] for b in ctx.bi15 if b[3] == -1]
        tops = [b[2] for b in ctx.bi15 if b[3] == 1]
        xs.extend(bots[-2:] if bots else [])
        xs.extend(tops[-2:] if tops else [])
        return sorted(set(round2(x) for x in xs))

    def reference_board(self, ctx: "MarketContext") -> str:
        px = ctx.rt["price"]
        lv = self.lv
        lines = [
            "── 今日价位参考（缠论关键位）──",
            f"  止损线        ≤ {lv['stop_loss']:.2f}  （跌破考虑减仓）",
            f"  强支撑        {lv['strong_support']:.2f}",
            f"  支撑区        {lv['support_zone'][0]:.2f} ~ {lv['support_zone'][1]:.2f}",
            f"  30分中枢      {lv['pivot_low_30m']:.2f} ~ {lv['pivot_high_30m']:.2f}",
            f"  60分中枢      {lv['pivot_low_60m']:.2f} ~ {lv['pivot_high_60m']:.2f}",
            f"  压力位        " + " / ".join(f"{r:.2f}" for r in lv["resistance"]),
        ]
        if ctx.zs30:
            lines.append(f"  [动态]30分中枢  {ctx.zs30[0]:.2f} ~ {ctx.zs30[1]:.2f}")
        sup = nearest_level(px, self.all_levels(ctx), above=False)
        res = nearest_level(px, self.all_levels(ctx), above=True)
        if sup:
            lines.append(f"  现价{px:.2f} 下方最近关键位 {sup:.2f}（距离 {(px-sup)/px*100:.2f}%）")
        if res:
            lines.append(f"  现价{px:.2f} 上方最近关键位 {res:.2f}（距离 {(res-px)/px*100:.2f}%）")
        return "\n".join(lines)

    def for_sell(self, ctx: "MarketContext", reason: str, strength: str) -> TradeAdvice:
        px = ctx.rt["price"]
        lv = self.lv
        res_list = sorted(lv["resistance"] + ([ctx.zs30[1]] if ctx.zs30 else []))
        top_bi = ctx.bi15[-1][2] if ctx.bi15 and ctx.bi15[-1][3] == 1 else px

        # 卖出区间：现价 ~ 上方最近压力（不超过0.8%）
        target_res = nearest_level(px, res_list, above=True) or lv["pivot_high_30m"]
        sell_hi = round2(min(target_res, px * 1.008, top_bi + 0.15))
        sell_lo = round2(max(px * 0.997, px - 0.25))

        # 做T买回观察区
        bb_lo = round2(lv["strong_support"])
        bb_hi = round2(lv["support_zone"][1])

        invalid = round2(max(lv["resistance"]) + 0.2)
        return TradeAdvice(
            action="卖出",
            strength=strength,
            reason=reason,
            price=px,
            sell_lo=sell_lo,
            sell_hi=sell_hi,
            buy_back_lo=bb_lo,
            buy_back_hi=bb_hi,
            stop_loss=round2(lv["stop_loss"]),
            signal_invalid=f"若放量突破 {invalid:.2f}，卖出信号失效，勿盲目做空",
        )

    def for_buy(self, ctx: "MarketContext", reason: str, strength: str) -> TradeAdvice:
        px = ctx.rt["price"]
        lv = self.lv
        bot_bi = ctx.bi15[-1][2] if ctx.bi15 and ctx.bi15[-1][3] == -1 else px

        buy_lo = round2(min(lv["strong_support"], bot_bi, lv["support_zone"][0]))
        buy_hi = round2(min(px + 0.15, lv["support_zone"][1], lv["pivot_low_30m"] - 0.02))

        if buy_hi < buy_lo:
            buy_hi = round2(buy_lo + 0.20)

        t_target = round2(lv["pivot_high_30m"])
        res1 = lv["resistance"][0]
        if px < lv["pivot_low_30m"]:
            t_target = round2(lv["pivot_low_30m"])

        return TradeAdvice(
            action="买入",
            strength=strength,
            reason=reason,
            price=px,
            buy_lo=buy_lo,
            buy_hi=buy_hi,
            t_sell_target=round2(max(t_target, res1 * 0.998)),
            stop_loss=round2(lv["stop_loss"]),
            signal_invalid=f"若跌破 {lv['strong_support']:.2f}，买入信号失效",
        )

    def for_stop(self, ctx: "MarketContext", reason: str) -> TradeAdvice:
        px = ctx.rt["price"]
        lv = self.lv
        return TradeAdvice(
            action="止损",
            strength="强",
            reason=reason,
            price=px,
            sell_lo=round2(px * 0.995),
            sell_hi=round2(px),
            buy_back_lo=round2(lv["stop_loss"] - 1.5),
            buy_back_hi=round2(lv["strong_support"]),
            stop_loss=round2(lv["stop_loss"]),
            signal_invalid="跌破止损位后勿急于抄底，等日线企稳",
        )

    def for_watch(self, ctx: "MarketContext", reason: str) -> TradeAdvice:
        px = ctx.rt["price"]
        lv = self.lv
        res = lv["resistance"]
        sell_lo = round2(lv["pivot_high_30m"])
        sell_hi = round2(res[1] if res[0] <= sell_lo + 0.05 else res[0])
        return TradeAdvice(
            action="观望",
            strength="中",
            reason=reason,
            price=px,
            buy_lo=round2(lv["support_zone"][0]),
            buy_hi=round2(lv["support_zone"][1]),
            sell_lo=sell_lo,
            sell_hi=sell_hi,
            signal_invalid=f"站回 {lv['pivot_low_30m']:.2f} 后再考虑买入",
        )


# ── 信号引擎 ──────────────────────────────────────────────


@dataclass
class MarketContext:
    rt: dict
    k15: List[dict]
    k30: List[dict]
    k60: List[dict]
    kday: List[dict]
    cfg: dict
    macd: Dict[str, dict] = field(default_factory=dict)
    bi15: List = field(default_factory=list)
    zs15: Optional[Tuple[float, float]] = None
    zs30: Optional[Tuple[float, float]] = None


class ChanSignalEngine:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.lv = cfg["levels"]
        self.tcfg = cfg.get("t_trading", {})
        self.guide = PriceGuide(cfg)

    def analyze(self, ctx: MarketContext) -> List[TradeAdvice]:
        px = ctx.rt["price"]
        lv = self.lv
        g = self.guide
        m15 = ctx.macd.get("15", {})
        m30 = ctx.macd.get("30", {})
        now = datetime.now().strftime("%H:%M")
        out: List[TradeAdvice] = []

        if px < lv["stop_loss"]:
            return [g.for_stop(ctx, f"跌破止损位 {lv['stop_loss']:.2f}")]

        if px < lv["strong_support"]:
            out.append(
                g.for_stop(
                    ctx,
                    f"跌破强支撑 {lv['strong_support']:.2f}，向 {lv['stop_loss']:.2f} 滑落风险",
                )
            )

        trap = self.tcfg.get("morning_trap_window", ["09:45", "11:00"])
        if trap[0] <= now <= trap[1] and m15.get("bar", 0) > 0:
            if ctx.zs30 and px < ctx.zs30[1]:
                out.append(
                    g.for_sell(ctx, "早盘冲高未破30分中枢上沿，易回落", "中")
                )

        if m15.get("cross") == "金叉" and m15.get("bar", 0) > 0:
            if px <= lv["support_zone"][1] + 0.3:
                out.append(g.for_buy(ctx, "15分MACD金叉+红柱", "中"))

        if m15.get("cross") == "死叉":
            out.append(g.for_sell(ctx, "15分MACD死叉", "中"))

        shrink = sum(
            1
            for k in ("15", "日")
            if ctx.macd.get(k, {}).get("bar", 0) < 0 and ctx.macd.get(k, {}).get("bar_shrink")
        )
        if shrink >= 2 and px <= lv["support_zone"][1]:
            out.append(
                g.for_buy(ctx, f"多级别MACD绿柱缩短({shrink}级)+近支撑", "中")
            )

        if (
            m30.get("bar", 0) < 0
            and not m30.get("bar_shrink", True)
            and ctx.zs30
            and px < ctx.zs30[0]
        ):
            out.append(
                g.for_watch(
                    ctx,
                    f"30分绿柱放大且低于中枢 {ctx.zs30[0]:.2f}，不宜追涨",
                )
            )

        if check_bottom_fractal(ctx.k15) and (
            m15.get("bar_shrink") or m15.get("bar", 0) > m15.get("bar_prev", 0)
        ):
            out.append(g.for_buy(ctx, "15分底分型+MACD改善", "强"))

        if check_top_fractal(ctx.k15):
            out.append(g.for_sell(ctx, "15分顶分型", "强"))

        for r in lv["resistance"]:
            if abs(px - r) / r < 0.004:
                out.append(g.for_sell(ctx, f"触及压力位 {r:.2f}", "强"))

        sup_lo, sup_hi = lv["support_zone"]
        if sup_lo <= px <= sup_hi and (shrink >= 1 or check_bottom_fractal(ctx.k15)):
            out.append(g.for_buy(ctx, f"落入支撑区 [{sup_lo:.2f},{sup_hi:.2f}]", "强"))

        if ctx.zs30:
            zd, zg = ctx.zs30
            if zd <= px < zg and m30.get("cross") == "金叉":
                out.append(g.for_buy(ctx, f"站回30分中枢 [{zd:.2f},{zg:.2f}]", "中"))

        aft = self.tcfg.get("afternoon_caution_after", "14:00")
        if now >= aft and m15.get("bar", 0) < m15.get("bar_prev", 0):
            out.append(g.for_watch(ctx, "午后15分绿柱放大，等收盘确认"))

        # 去重：同 action 留最强
        best: Dict[str, TradeAdvice] = {}
        rank = {"强": 3, "中": 2, "弱": 1}
        for a in out:
            if a.action not in best or rank[a.strength] > rank[best[a.action].strength]:
                best[a.action] = a

        result = list(best.values())
        acts = {a.action for a in result}

        if "止损" in acts:
            return [best["止损"]]

        if "卖出" in acts and "买入" in acts:
            if check_top_fractal(ctx.k15):
                result = [a for a in result if a.action != "买入"]
            elif check_bottom_fractal(ctx.k15):
                result = [a for a in result if a.action != "卖出"]
            elif ctx.zs30 and px < ctx.zs30[0]:
                result = [a for a in result if a.action != "买入"]
            else:
                result = [a for a in result if a.action != "卖出"]

        if "观望" in acts:
            if not any(a.action == "买入" and a.strength == "强" for a in result):
                result = [a for a in result if a.action != "买入"]

        return result


# ── 日志 ──────────────────────────────────────────────────


class TradeLogger:
    def __init__(self, cfg: dict):
        self.cooldown = cfg.get("alert_cooldown_sec", 300)
        self._last: Dict[str, float] = {}
        self.log_path = SCRIPT_DIR / cfg.get("log_file", "ganfeng_trades.log")
        self.trade_log = SCRIPT_DIR / cfg.get("trade_log_file", "ganfeng_trade_signals.log")

    def _cooldown_ok(self, key: str) -> bool:
        now = time.time()
        if key in self._last and now - self._last[key] < self.cooldown:
            return False
        self._last[key] = now
        return True

    def _write(self, path: Path, text: str) -> None:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)

    def format_advice(self, adv: TradeAdvice, stock_name: str) -> str:
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        lines = [
            "",
            "=" * 58,
            f"[{ts}] ★ {adv.action} ★  强度:{adv.strength}  {stock_name}",
            f"  触发原因: {adv.reason}",
            f"  现价:     {adv.price:.2f}",
        ]

        if adv.action == "卖出":
            lines += [
                f"  ┌─ 卖出价格指导 ─────────────────────────",
                f"  │  建议挂单区间:  {adv.sell_lo:.2f} ~ {adv.sell_hi:.2f} 元",
                f"  │  说明: 接近区间上沿多卖、下沿少卖；可分批挂单",
                f"  ├─ 做T买回观察 ─────────────────────────",
                f"  │  回落买回区间:  {adv.buy_back_lo:.2f} ~ {adv.buy_back_hi:.2f} 元",
                f"  │  说明: 卖出后等待价格回落到该区间再考虑买回",
                f"  ├─ 风控 ─────────────────────────────────",
                f"  │  止损参考:      ≤ {adv.stop_loss:.2f}",
                f"  └─ {adv.signal_invalid}",
            ]
        elif adv.action == "买入":
            lines += [
                f"  ┌─ 买入价格指导 ─────────────────────────",
                f"  │  建议挂单区间:  {adv.buy_lo:.2f} ~ {adv.buy_hi:.2f} 元",
                f"  │  说明: 靠近区间下沿分批买，不追涨超过上沿",
                f"  ├─ 做T卖出目标 ─────────────────────────",
                f"  │  高抛参考价:    ≥ {adv.t_sell_target:.2f} 元",
                f"  │  说明: 买入后反弹至目标位可考虑做T卖出",
                f"  ├─ 风控 ─────────────────────────────────",
                f"  │  止损参考:      ≤ {adv.stop_loss:.2f}",
                f"  └─ {adv.signal_invalid}",
            ]
        elif adv.action == "止损":
            lines += [
                f"  ┌─ 减仓价格指导 ─────────────────────────",
                f"  │  建议卖出区间:  {adv.sell_lo:.2f} ~ {adv.sell_hi:.2f} 元",
                f"  │  说明: 优先保全本金，可市价或限价下限挂单",
                f"  ├─ 后续观察 ─────────────────────────────",
                f"  │  企稳买回区间:  {adv.buy_back_lo:.2f} ~ {adv.buy_back_hi:.2f} 元",
                f"  └─ {adv.signal_invalid}",
            ]
        else:  # 观望
            lines += [
                f"  ┌─ 观望（暂不操作）─────────────────────",
                f"  │  若回落到买入区: {adv.buy_lo:.2f} ~ {adv.buy_hi:.2f}",
                f"  │  若反弹到卖出区: {adv.sell_lo:.2f} ~ {adv.sell_hi:.2f}",
                f"  └─ {adv.signal_invalid}",
            ]

        lines.append("=" * 58)
        return "\n".join(lines)

    def log_advice(self, adv: TradeAdvice, stock_name: str, force: bool = False) -> None:
        compact = adv.compact_signal()
        if not compact:
            return
        if not force and not self._cooldown_ok(adv.key()):
            return
        print(compact, flush=True)
        self._write(self.trade_log, compact + "\n")


# ── 主流程 ────────────────────────────────────────────────


def is_trading_time(now: Optional[datetime] = None) -> bool:
    now = now or datetime.now()
    if now.weekday() >= 5:
        return False
    t = now.time()
    return dtime(9, 30) <= t <= dtime(11, 30) or dtime(13, 0) <= t <= dtime(15, 0)


def wait_market_open() -> None:
    while not is_trading_time():
        time.sleep(30)


def load_config() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


def build_context(cfg: dict) -> MarketContext:
    secid = cfg["secid"]
    k15 = fetch_klines(secid, 15, 500)
    k30 = fetch_klines(secid, 30, 300)
    bi15 = build_bi(k15)
    bi30 = build_bi(k30)
    ctx = MarketContext(
        rt=fetch_realtime(secid),
        k15=k15,
        k30=k30,
        k60=fetch_klines(secid, 60, 200),
        kday=fetch_klines(secid, 101, 120),
        cfg=cfg,
        bi15=bi15,
        zs15=zhongshu(bi15, 8),
        zs30=zhongshu(bi30, 6),
    )
    for label, kl in [("15", k15), ("30", k30), ("60", ctx.k60), ("日", ctx.kday)]:
        ctx.macd[label] = macd_snapshot(kl)
    return ctx


def format_status(ctx: MarketContext) -> str:
    rt = ctx.rt
    lines = [
        f"{rt['name']}({rt['code']})  现价 {rt['price']:.2f}  涨跌 {rt['pct']:+.2f}%"
        f"  今开 {rt['open']:.2f}  高 {rt['high']:.2f}  低 {rt['low']:.2f}",
    ]
    for label in ("15", "30", "60", "日"):
        m = ctx.macd.get(label, {})
        if m:
            extra = " 柱缩短" if m.get("bar_shrink") and m["bar"] < 0 else ""
            lines.append(
                f"  MACD[{label:>2}] 柱={m['bar']:+.3f}  {m['cross']}{extra}"
            )
    return "\n".join(lines)


def run_once(
    cfg: dict,
    logger: TradeLogger,
    *,
    auto_levels: bool = True,
    write_levels: bool = False,
) -> dict:
    if auto_levels:
        cfg = apply_live_levels(cfg)
        if write_levels:
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
                f.write("\n")
    ctx = build_context(cfg)
    advices = ChanSignalEngine(cfg).analyze(ctx)
    for adv in sorted(advices, key=lambda a: {"强": 0, "中": 1, "弱": 2}[a.strength]):
        logger.log_advice(adv, cfg["stock_name"])
    return cfg


def main() -> None:
    parser = argparse.ArgumentParser(description="赣锋锂业缠论监控（日志+价格指导）")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=int, default=None)
    parser.add_argument("--no-cooldown", action="store_true", help="不限制重复信号冷却")
    parser.add_argument(
        "--static-levels",
        action="store_true",
        help="使用 config.json 固定关键位，不随行情重算",
    )
    parser.add_argument(
        "--write-levels",
        action="store_true",
        help="每次重算关键位后写回 config.json",
    )
    args = parser.parse_args()

    cfg = load_config()
    if args.interval:
        cfg["poll_interval_sec"] = args.interval
    if args.no_cooldown:
        cfg["alert_cooldown_sec"] = 0

    auto_levels = not args.static_levels and cfg.get("auto_update_levels", True)
    logger = TradeLogger(cfg)

    if args.once:
        run_once(cfg, logger, auto_levels=auto_levels, write_levels=args.write_levels)
        return

    wait_market_open()
    while is_trading_time():
        try:
            cfg = run_once(
                cfg,
                logger,
                auto_levels=auto_levels,
                write_levels=args.write_levels,
            )
        except Exception as e:
            print(f"[错误] {e}", file=sys.stderr)
        time.sleep(cfg.get("poll_interval_sec", 30))


if __name__ == "__main__":
    main()
