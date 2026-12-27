#!/usr/bin/env python3
"""安装向导第一步先问域名、第二步选核心（仓库主人 2026-12-19：
「有些人可能没有域名，所以让先填域名或者不填后面的程序就更好做」）。
没域名时选协议的回车默认不带只能自签的那几个；有域名时默认不变。"""
import os, sys, io, contextlib, importlib.util
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location("xy", os.path.join(ROOT, "xy-installer.py"))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)

def run(answers):
    seen, prompts = {}, []
    def pick(title, opts, default=None):
        seen[title] = default
        return []
    m._pick = pick
    m._installed_state = lambda: ({}, [], [])
    m.read_saved_links = lambda: []
    m.cert_info = lambda: {"exists": False, "domain": "", "wildcard": False, "issuer": "", "secs": 0}
    ans = iter(answers)
    def ask(p=""):
        prompts.append(p)
        return next(ans, "")
    m._ask = ask
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            m.install_flow()
        except (SystemExit, StopIteration):
            pass
    sb = next((v for k, v in seen.items() if "sing-box" in k), "无")
    return prompts, sb, buf.getvalue()

prompts, sb, out = run(["", "3"])          # 没域名 + sing-box（选核心 3）
check(f"第一问是域名、第二问是选核心（{prompts[:2]}）",
      "域名" in prompts[0] and "选择核心" in prompts[1])
risky = set(m.selfsigned_risky(list(m.SB), list(m.XRAY)))
check(f"没域名：sing-box 回车默认不带自签协议（{sb}）",
      sb is not None and not (set(sb) & risky) and "hy2" in sb)

prompts, sb, out = run(["example.com", "3"])
check(f"有域名：sing-box 回车全装、naive 手动才装（{sb}）", sb == [n for n in m.SB if n != "naive"])

_, _, out = run(["", "3"])
check("只装 sing-box：提醒不混 xray 的 xhttp-tls / trojan", "xhttp-tls" not in out and "trojan" not in out)
_, _, out = run(["", "1"])
check("双核：提醒两边的自签协议都列", "xhttp-tls" in out and "vmess-httpupgrade" in out)
_, _, out = run(["", "2"])
check("只装 xray：提醒不混 sing-box 的、也不提 hy2",
      "vmess-httpupgrade" not in out and "tuic" not in out and "hy2" not in out and "只装 reality" in out)

print("ALL PASS" if not bad else f"{bad} 项没过"); sys.exit(1 if bad else 0)
