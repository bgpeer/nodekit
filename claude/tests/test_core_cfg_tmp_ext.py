#!/usr/bin/env python3
"""_write_core_cfg 临时文件名以 .json 结尾（2026-12-24 真机全新安装：
临时文件 config.json.new 交 xray run -test 校验，xray 按扩展名推断格式，
.new 不认，报 Failed to get format，安装回滚）。"""
import os, json, tempfile, importlib.util
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location("xy", os.path.join(ROOT, "xy-installer.py"))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)

with tempfile.TemporaryDirectory() as d:
    path = os.path.join(d, "config.json")
    with open(path, "w") as f:
        json.dump({"old": 1}, f)
    seen = []
    m.core_check = lambda binpath, cfg: (seen.append(cfg), (True, ""))[1]
    m._write_core_cfg("xray", "/bin/xray", path, {"new": 2})
    check(f"校验的临时文件以 .json 结尾（{seen}）", seen and seen[0].endswith(".json"))
    check("校验通过后正式文件已替换", json.load(open(path)) == {"new": 2})
    check("临时文件不残留", not os.path.exists(seen[0]))

    m.core_check = lambda binpath, cfg: (seen.append(cfg), (False, "boom"))[1]
    try:
        m._write_core_cfg("xray", "/bin/xray", path, {"new": 3})
        raised = False
    except RuntimeError:
        raised = True
    check("校验失败抛错", raised)
    check("校验失败旧配置不动", json.load(open(path)) == {"new": 2})
    check("校验失败临时文件被清", not os.path.exists(seen[-1]))

print("FAIL" if bad else "OK")
raise SystemExit(1 if bad else 0)
