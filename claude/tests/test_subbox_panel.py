#!/usr/bin/env python3
"""sing-box 订阅模板的 Web 面板（2026-12-14 仓库主人确认加回）：
zashboard 从 3.23.0 起不再支持 sing-box（连 Clash API 兼容接口也不接），
之前模板里的 zashboard 下载地址因此被删；sing-box 的 clash_api + external_ui
本身一直都在。钉住：模板用 Yacd-meta 当面板、文件里不再出现 zashboard、
clash_api 原有字段不被动掉。
注意 external_ui_http_client 不能写：文档/dev 分支里有，但 1.15.0-beta.1
核心不认，写了订阅更新直接报 unknown field（2026-12-14 真机实测）。
面板下载走默认出站（漏网之鱼选择器），一样是代理。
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
check("不写 external_ui_http_client（1.15.0-beta.1 核心不认）",
      "external_ui_http_client" not in ca)
check("clash_api 原有字段还在（external_controller / default_mode）",
      bool(ca.get("external_controller")) and ca.get("default_mode") == "规则")

print("ALL PASS" if bad == 0 else f"FAILURES: {bad}")
sys.exit(1 if bad else 0)
