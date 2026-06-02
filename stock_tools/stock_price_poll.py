#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
定时输出当前股价（仅价格，无缠论分析）。

用法:
  python3 stock_price_poll.py              # 按 config.json 间隔循环
  python3 stock_price_poll.py --once       # 输出一次后退出
  python3 stock_price_poll.py -i 10        # 每 10 秒输出一次
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

try:
    import requests
except ImportError:
    print("请先安装: pip3 install requests", file=sys.stderr)
    sys.exit(1)

SCRIPT_DIR = Path(__file__).resolve().parent
CONFIG_PATH = SCRIPT_DIR / "config.json"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"}


def load_config() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


def fetch_price(secid: str) -> dict:
    url = (
        "http://push2.eastmoney.com/api/qt/stock/get?"
        f"secid={secid}&fields=f43,f57,f58,f170"
    )
    r = requests.get(url, headers=UA, timeout=12)
    r.raise_for_status()
    d = r.json()["data"]
    return {
        "code": d["f57"],
        "name": d["f58"],
        "price": d["f43"] / 100,
        "pct": d["f170"] / 100,
    }


def format_line(q: dict) -> str:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return f"{ts}  {q['price']:.2f}  {q['pct']:+.2f}%"


def main() -> None:
    parser = argparse.ArgumentParser(description="定时输出当前股价")
    parser.add_argument("--once", action="store_true", help="只输出一次")
    parser.add_argument(
        "-i",
        "--interval",
        type=int,
        default=None,
        metavar="SEC",
        help="轮询间隔（秒），默认读 config.json 的 poll_interval_sec",
    )
    args = parser.parse_args()

    cfg = load_config()
    secid = cfg["secid"]
    interval = args.interval if args.interval is not None else cfg.get("poll_interval_sec", 10)

    try:
        while True:
            q = fetch_price(secid)
            print(format_line(q), flush=True)
            if args.once:
                break
            time.sleep(interval)
    except KeyboardInterrupt:
        print(file=sys.stderr)


if __name__ == "__main__":
    main()
