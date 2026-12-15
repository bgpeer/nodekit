#!/usr/bin/env python3
"""私有 DNS 的 IPv6 监听（2026-12-15 仓库主人确认，实机两次回滚后修正）：
dns.bind_hosts 只放 0.0.0.0 本来就是双栈（AGH 官方文档），补 :: 会重复
绑定起不来，绝不能动；只把 http.address 改 '[::]:端口'（后台/DoH 双栈）。
没 IPv6 的机器不动；用户自己改过的绑定不碰；起不来回滚。
"""
import os, sys, tempfile, importlib.util
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)
spec = importlib.util.spec_from_file_location("agh", os.path.join(ROOT, "adguard-dns.py"))
a = importlib.util.module_from_spec(spec); spec.loader.exec_module(a)

YAML = """http:
  address: 0.0.0.0:3000
dns:
  bind_hosts:
    - 0.0.0.0
  port: 53
"""
tmp = tempfile.mkdtemp()
y = os.path.join(tmp, "AdGuardHome.yaml")
a._agh_yaml = lambda: y
a._installed = lambda: True
a._running = lambda: True
a._port_busy = lambda p: "AdGuardHome"
restarts = []
a.sh = lambda cmd, check=True: restarts.append(cmd) or ""

def run_case(txt, has_v6=True):
    open(y, "w").write(txt)
    restarts.clear()
    a._has_ipv6 = lambda: has_v6
    a._ensure_ipv6_listen()
    return open(y).read()

out = run_case(YAML)
check("bind_hosts 不动（0.0.0.0 本来就双栈，补 :: 会重复绑定）", "- 0.0.0.0" in out and "::" not in out.split("bind_hosts:")[1].split("port:")[0])
check("http.address 改双栈 [::]（带引号，不然 YAML 解析坏）", "address: '[::]:3000'" in out)
check("带引号的 address 仍能读出后台端口", a._current_web_port() == 3000)
check("改完重启一次", restarts == ["systemctl restart AdGuardHome"])

out = run_case(YAML, has_v6=False)
check("没 IPv6：原样不动", out == YAML and restarts == [])

out = run_case(out.replace("0.0.0.0:3000", "'[::]:3000'"))
check("已经双栈：不重复改、不重启", restarts == [])

custom = YAML.replace("- 0.0.0.0", "- 127.0.0.1").replace("0.0.0.0:3000", "127.0.0.1:3000")
out = run_case(custom)
check("用户自己绑的地址：不碰", out == custom and restarts == [])

a._running = lambda: False
out = run_case(YAML)
check("重启起不来：回滚原配置", out == YAML and len(restarts) == 2)
a._running = lambda: True

print("ALL PASS" if bad == 0 else f"FAILURES: {bad}")
sys.exit(1 if bad else 0)
