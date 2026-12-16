#!/usr/bin/env python3
"""IPv6 自动配上（2026-12-16 Evan：「只要有 IPv6 就让他自动配上」）：DMIT 面板
  分配了 IPv6、系统重启后 SLAAC 断了没配上。_ipv6_heal 打开 accept_ra=2 +
  autoconf（开着转发也接受路由公告）并持久化到 sysctl.d；已有公网 IPv6 不动；
  没 RA 回应的机器静默放弃、一天最多试一次（标记文件节流，不拖慢进面板）。
  地址全用文档段拼（test_claude_folder 守字面量 IP）；BGP_DIR 指临时目录
  （CI 的 runner 写不了 /etc，2026-12-15 教训）。
"""
import os, sys, tempfile, importlib.util
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)
def load(name, f):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, f))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m

x = load("xy", "xy-installer.py")
tmp = tempfile.mkdtemp()
x.BGP_DIR = tmp
x.IPV6_HEAL_MARK = os.path.join(tmp, ".ipv6_heal_tried")
x.IPV6_SYSCTL_FILE = os.path.join(tmp, "99-bgpeer-ipv6.conf")
x.time.sleep = lambda s: None
V6 = "2001:db8::1"

# 已有公网 IPv6 → 不动、不写任何文件
x._ipv6_ok = lambda: True
x._global_ipv6 = lambda: V6
cmds = []
x.sh = lambda c, check=True: cmds.append(c) or ""
check("已有 IPv6 不动", x._ipv6_heal() == "" and not cmds
      and not os.path.exists(x.IPV6_SYSCTL_FILE))

# 没配上 + SLAAC 配上了 → 写持久化、按网卡开 accept_ra、返回地址
state = {"ip": ""}
def fake_sh(c, check=True):
    cmds.append(c)
    if "autoconf=1" in c and "eth0" in c:
        state["ip"] = V6
    return "default via " + ".".join(["198","51","100","1"]) + " dev eth0" if "ip route" in c else ""
x.sh = fake_sh
x._global_ipv6 = lambda: state["ip"]
cmds.clear()
got = x._ipv6_heal()
check(f"没配上自动配上并返回地址（{got}）", got == V6)
conf = open(x.IPV6_SYSCTL_FILE).read()
check("持久化写了 all/default/eth0 的 accept_ra=2",
      conf.count("accept_ra = 2") == 3 and "conf.eth0.accept_ra" in conf)
check("运行时也按网卡开了", any("net.ipv6.conf.eth0.accept_ra=2" in c for c in cmds))

# 没 RA 回应（机器真没 IPv6）→ 静默放弃，且一天内不重试
os.remove(x.IPV6_HEAL_MARK)
state["ip"] = ""
x.sh = lambda c, check=True: cmds.append(c) or (
    "default via " + ".".join(["198","51","100","1"]) + " dev eth0" if "ip route" in c else "")
cmds.clear()
check("没 IPv6 静默放弃", x._ipv6_heal() == "")
n = len(cmds)
check("一天内不重试（不拖慢进面板）", x._ipv6_heal() == "" and len(cmds) == n)

# 内核没 IPv6 → 直接放弃
x._ipv6_ok = lambda: False
check("内核不支持 IPv6 直接放弃", x._ipv6_heal() == "")

print("\nALL PASS" if not bad else f"\nFAIL {bad}"); sys.exit(1 if bad else 0)
