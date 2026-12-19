#!/usr/bin/env python3
"""测速组改名：随机 → 自动选择（仓库主人 2026-12-19：
「把我脚本的那个随机改成自动选择吧」）。三份模板 + 主脚本的国家组名
全部统一，旧名一个不留；随机端口等无关的「随机」不动。"""
import os, importlib.util
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)

def read(p):
    with open(os.path.join(ROOT, p), encoding="utf-8") as f:
        return f.read()

spec = importlib.util.spec_from_file_location("xy", os.path.join(ROOT, "xy-installer.py"))
x = importlib.util.module_from_spec(spec); spec.loader.exec_module(x)

check("主脚本：国家组全是「自动选择」结尾",
      all(name.endswith("自动选择") for name, _ in x.COUNTRY_GROUPS))
check("主脚本：其他/中国组已改名",
      x.OTHER_GROUP == "🎲其他自动选择" and x.CN_GROUP == "🇨🇳中国自动选择")

for f, new in [("sub-template.yaml", "♻️全部自动选择"),
               ("shadowrocket-template.conf", "♻️全部自动选择"),
               ("subbox-template.json", "♻️自动选择")]:
    s = read(f)
    check(f"{f}：有新名「{new}」、无旧名", new in s and "全部随机" not in s and "♻️随机" not in s)

s = read("xy-installer.py")
check("主脚本：旧组名一个不留",
      all(w not in s for w in ["全部随机", "其他随机", "中国随机", "日本随机", "美国随机"]))
check("无关的「随机」没动（随机端口还在）", "随机端口" in s)

print("FAIL" if bad else "OK")
raise SystemExit(1 if bad else 0)
