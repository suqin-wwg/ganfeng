#!/bin/bash
# 启动赣锋锂业缠论监控
cd "$(dirname "$0")"
exec python3 ganfeng_chan_monitor.py "$@"
