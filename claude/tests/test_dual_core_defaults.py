#!/usr/bin/env python3
"""双核一起装（选核心按 1 / 回车默认）时回车的默认（仓库主人 10/29：「singbox回车只安装Xray这边没有的全部协议，
  Xray这边回车安装全部协议」，听了两条后果后选「按你建议的改」）：xray 回车 = 全部但不含 trojan；
  sing-box 回车 = xray 没选的 + reality-vision（xray 的 reality sing-box 系客户端连不上）。
  2026-12-23 仓库主人：「我想把Xray调成先选协议，第二再选singbox」——双核先问 xray、再问 sing-box，
  sing-box 的默认按 xray 实际选完的现算，xray 手动取消的 sing-box 默认补上。
  只装一个核心（2 Xray / 3 Sing-box）时回车全装（naive 除外，2026-12-27 起手动勾才装）。
"""
import os, sys, io, contextlib, importlib.util
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location("xy", os.path.join(ROOT, "xy-installer.py"))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)

class Stop(Exception):
    pass
def run(core, xr_pick=None):
    seen, order = {}, []
    def pick(title, opts, default=None):
        seen[title] = default
        order.append(title)
        if "xray" in title:
            # 模拟回车：照默认选（单核 default=None 表示全装，这里回空让向导退出即可）
            return list(xr_pick) if xr_pick is not None else list(default or [])
        raise Stop                                      # sing-box 默认已记下，截断向导后面的提问
    m._pick = pick
    m._installed_state = lambda: ({}, [], [])
    m.read_saved_links = lambda: []
    m.cert_info = lambda: {"exists": False, "domain": "", "wildcard": False, "issuer": "", "secs": 0}
    ans = iter(["example.com", core])   # 第一步先问域名（2026-12-19），第二步选核心
    m._ask = lambda p="": next(ans, "")
    with contextlib.redirect_stdout(io.StringIO()):
        try:
            m.install_flow()
        except (Stop, SystemExit, StopIteration):
            pass
    sb = next((v for k, v in seen.items() if "sing-box" in k), "无")
    xr = next((v for k, v in seen.items() if "xray" in k), "无")
    return sb, xr, order

sb, xr, order = run("1")
check(f"双核先问 xray、再问 sing-box（{order}）",
      len(order) == 2 and "xray" in order[0] and "sing-box" in order[1])
check(f"双核：sing-box 回车 = xray 没选的 + reality-vision（{sb}）",
      sb == ["hy2", "reality-vision", "tuic", "vmess-httpupgrade", "anytls", "grpc-tls"])
check(f"双核：xray 回车 = 全部、不含 trojan（{xr}）", xr == [n for n in m.XRAY if n != "trojan"] and "trojan" not in xr)
check("两边的协议加起来什么都不缺（trojan/naive 照样能手动勾）",
      set(sb) | set(xr) | {"trojan", "naive"} == set(m.SB) | set(m.XRAY))
# xray 手动取消 vless-ws → sing-box 默认现算补上，不漏装
sb2, _, _ = run("1", xr_pick=[n for n in m.XRAY if n not in ("trojan", "vless-ws")])
check(f"xray 手动取消 vless-ws：sing-box 默认补上（{sb2}）", "vless-ws" in sb2)
sb3, _, _ = run("3")
_, xr2, _ = run("2")
check(f"只装一个核心：回车全装、naive 手动才装（{sb3} / {xr2}）",
      sb3 == [n for n in m.SB if n != "naive"] and xr2 is None)
print("ALL PASS" if not bad else f"{bad} 项没过"); sys.exit(1 if bad else 0)
