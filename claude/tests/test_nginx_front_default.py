#!/usr/bin/env python3
"""安装向导 443 回车走推荐方案（仓库主人 2026-12-24：「大家装的时候都是一路回车的」；
2026-12-25 三问合并成一问「443 方案」后，本测试钉住无 ws 无 reality 分支：
有域名只装 hy2 时回车/选 1 = nginx 前置（伪装站进 443），选 2 = 都不用。
完整状态矩阵在 test_443_scheme.py。"""
import os, sys, io, contextlib, importlib.util
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location("xy", os.path.join(ROOT, "xy-installer.py"))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)

def run(scheme_ans):
    # 有域名 + 只装 sing-box hy2（无 ws 无 reality）；确认开始答 n 取消，不真装。
    prompts = []
    m._pick = lambda title, opts, default=None: ["hy2"]
    m._installed_state = lambda: ({}, [], [])
    m.read_saved_links = lambda: []
    m.cert_info = lambda: {"exists": False, "domain": "", "wildcard": False, "issuer": "", "secs": 0}
    m.ask_reality_sni = lambda *a, **k: ("", False)
    m._ask_free = lambda p="": ""
    m.run_asks = lambda *a, **k: None
    m.recap_lines = lambda *a, **k: []
    ans = iter(["node.example", "3", scheme_ans, "n"])
    def ask(p=""):
        prompts.append(p)
        return next(ans, "")
    m._ask = ask
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.install_flow()
    return prompts, buf.getvalue()

prompts, out = run("")
check(f"443 只问一问、回车 = 1（{[p for p in prompts if '443' in p]}）",
      sum("443 方案" in p for p in prompts) == 1)
check("回车 = 开 nginx 前置（伪装站）",
      "nginx前置（伪装站走443）" in out and m.G.get("nginx") == "1"
      and m.G.get("reality443") == "" and m.G.get("sni_split") == "")

_, out = run("1")
check("选 1 = 开 nginx 前置", "nginx前置（伪装站走443）" in out and m.G.get("nginx") == "1")

_, out = run("2")
check("选 2 = 都不用", "都不用" in out and m.G.get("nginx") == ""
      and m.G.get("reality443") == "" and m.G.get("sni_split") == "")

print("ALL PASS" if not bad else f"{bad} 项没过"); sys.exit(1 if bad else 0)
