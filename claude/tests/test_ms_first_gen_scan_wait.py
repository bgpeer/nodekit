#!/usr/bin/env python3
"""第一次生成媒体库：批量通知后等 Emby 扫完再对齐（2026-12-25 真机新机
首装：剧集详情页共0季没播放列表，第二次生成才出来）。"""
import os, re
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
src = open(os.path.join(ROOT, "media-stack.py")).read()
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)

i = src.find("emby_notify_bulk(key, sorted(snap1 - snap0)")
seg = src[i:i+1200]
check("批量通知后有首生成判断", "if not snap0:" in seg)
check("首生成等扫描完成", "emby_scan_wait" in seg and "force=True" in seg)
check("等扫描在 align_library 之前", src.find("第一次生成：等 Emby") < src.find("align_library(d, key, heal=False, migrate=False)", i))
print("FAIL" if bad else "OK")
raise SystemExit(1 if bad else 0)
