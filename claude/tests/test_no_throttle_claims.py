#!/usr/bin/env python3
"""用户可见文案不提运营商限速（仓库主人 2026-12-27：「不要说误导人的话了
不管他现不限速都不要说出来」）。

443 方案/增删布局只讲端口与布局后果，不承诺前置能避开限速、也不警告
走自己端口会被限速。只钉这几句说法，不误伤无关限速（UDP 高端口丢包
提示、网盘限速等照旧）。
"""
import os
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)

PHRASES = ("保ws不被限速", "保 ws 不被限速", "不被限速",
           "可能被运营商限速", "被运营商限速", "可能被限速")
for rel in ("xy-installer.py", "docs/01-install.md"):
    text = open(os.path.join(ROOT, rel), encoding="utf-8").read()
    for ph in PHRASES:
        check(f"{rel} 无「{ph}」", ph not in text)

docs = open(os.path.join(ROOT, "docs/01-install.md"), encoding="utf-8").read()
check("docs 443 表前置文案只讲共用端口",
      "nginx 前置（ws 藏 443，与伪装站共用端口）" in docs)

print("全部通过" if not bad else f"{bad} 项失败")
raise SystemExit(1 if bad else 0)
