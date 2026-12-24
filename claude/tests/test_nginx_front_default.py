#!/usr/bin/env python3
"""安装向导 nginx 前置提问默认开（仓库主人 2026-12-24：
「这个应该设置成回车或输入y就装，谁还输入n了，因为大家装的时候都是一路回车的」）。
回车 / y = 开，n = 不开，提示写 [Y/n]，跟后面 SNI 分流、reality 绑 443 两问对齐。"""
import os, sys, io, contextlib, importlib.util
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location("xy", os.path.join(ROOT, "xy-installer.py"))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)

def run(nginx_ans):
    # 有域名 + 只装 sing-box hy2（不带 reality-vision，后面 SNI 分流 / reality 绑 443
    # 两问都不会问，汇总屏直接报 nginx 前置是 / 否）；确认开始答 n 取消，不真装。
    prompts = []
    m._pick = lambda title, opts, default=None: ["hy2"]
    m._installed_state = lambda: ({}, [], [])
    m.read_saved_links = lambda: []
    m.cert_info = lambda: {"exists": False, "domain": "", "wildcard": False, "issuer": "", "secs": 0}
    m.ask_reality_sni = lambda *a, **k: ("", False)
    m._ask_free = lambda p="": ""
    m.run_asks = lambda *a, **k: None
    m.recap_lines = lambda *a, **k: []
    ans = iter(["node.example", "3", nginx_ans, "n"])
    def ask(p=""):
        prompts.append(p)
        return next(ans, "")
    m._ask = ask
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.install_flow()
    return prompts, buf.getvalue()

prompts, out = run("")
check(f"nginx 前置提示为 [Y/n]（{[p for p in prompts if 'nginx' in p]}）",
      any("nginx 前置" in p and "[Y/n]" in p for p in prompts))
check("回车 = 开 nginx 前置", "nginx前置: 是" in out and m.G.get("nginx") == "1")

_, out = run("y")
check("y = 开 nginx 前置", "nginx前置: 是" in out and m.G.get("nginx") == "1")

_, out = run("n")
check("n = 不开 nginx 前置", "nginx前置: 否" in out and m.G.get("nginx") == "")

print("ALL PASS" if not bad else f"{bad} 项没过"); sys.exit(1 if bad else 0)
