#!/usr/bin/env python3
"""sing-box 订阅模板的 Web 面板（2026-12-14 仓库主人确认加回）：
zashboard 从 3.23.0 起不再支持 sing-box（连 Clash API 兼容接口也不接），
之前模板里的 zashboard 下载地址因此被删；sing-box 的 clash_api + external_ui
本身一直都在（1.14 还加了 external_ui_http_client）。钉住：模板用 Yacd-meta
当面板、文件里不再出现 zashboard、面板下载走代理选择器（GitHub 直连常下不动），
且 clash_api 原有字段不被动掉。
"""
import os, sys, json
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)

raw = open(os.path.join(ROOT, "subbox-template.json"), encoding="utf-8").read()
tpl = json.loads(raw)
ca = tpl["experimental"]["clash_api"]

check("模板里不再出现 zashboard", "zashboard" not in raw.lower())
check("clash_api.external_ui 已设置（面板目录）",
      isinstance(ca.get("external_ui"), str) and bool(ca["external_ui"]))
check("面板下载地址是 Yacd-meta",
      "Yacd-meta" in ca.get("external_ui_download_url", ""))
tags = {o.get("tag") for o in tpl["outbounds"] if isinstance(o, dict)}
detour = (ca.get("external_ui_http_client") or {}).get("detour")
check("面板下载 detour 指向模板里存在的出站", detour in tags)
check("面板下载不走直连（GitHub 直连常下不动）", detour != "🎯直连")
check("clash_api 原有字段还在（external_controller / default_mode）",
      bool(ca.get("external_controller")) and ca.get("default_mode") == "规则")

print("ALL PASS" if bad == 0 else f"FAILURES: {bad}")
sys.exit(1 if bad else 0)
