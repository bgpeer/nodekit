#!/usr/bin/env python3
"""每月 nginx 自动升级后自动重启一次（2026-12-14 仓库主人确认）：
只在真升级了才重启，没升级的月份不白断连接；只限 cron 的 --nginx-upgrade
入口，手动跑优化/装 nginx 时不自作主张重启；nginx -t 没过也不重启，
免得重启进一个起不来的 nginx。
"""
import os, sys, tempfile, importlib.util
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)
spec = importlib.util.spec_from_file_location("netopt", os.path.join(ROOT, "net-optimize.py"))
n = importlib.util.module_from_spec(spec); spec.loader.exec_module(n)
check(f"版本号 ≥ 4.5.29（{n.VERSION}）", tuple(map(int, n.VERSION.split("."))) >= (4, 5, 29))

R = type("R", (), {})
def res(rc=0, stdout="", stderr=""):
    r = R(); r.returncode = rc; r.stdout = stdout; r.stderr = stderr; return r

tmp = tempfile.mkdtemp()
n.NGINX_LOG = os.path.join(tmp, "nginx-auto-upgrade.log")
n.have_cmd = lambda name: True
n.apt = lambda args, timeout=900: res(0)

def scenario(before, after, nginx_t_rc=0):
    """假造一轮 cmd_nginx_upgrade：nginx -v 第一次报 before，之后报 after。"""
    calls = []
    state = {"v": 0}
    def fake_run(cmd, timeout=15, env_extra=None, text_input=None):
        calls.append(cmd)
        if cmd == ["nginx", "-v"]:
            state["v"] += 1
            ver = before if state["v"] == 1 else after
            return res(0, stderr=f"nginx version: nginx/{ver}")
        if cmd[:1] == ["dpkg-query"]:
            return res(0, stdout="install ok installed")
        if cmd == ["nginx", "-t"]:
            return res(nginx_t_rc, stderr="test failed" if nginx_t_rc else "test is successful")
        if cmd[:2] == ["apt-cache", "policy"]:
            return res(0, stdout="nginx:\n  Installed: " + after)
        return res(0)
    n.run = fake_run
    return calls

calls = scenario("1.31.8", "1.31.9")
n.cmd_nginx_upgrade(reboot_if_upgraded=True)
check("真升级了 + cron 入口：自动重启一次", calls.count(["reboot"]) == 1)

calls = scenario("1.31.9", "1.31.9")
n.cmd_nginx_upgrade(reboot_if_upgraded=True)
check("没升级：不重启", ["reboot"] not in calls)

calls = scenario("1.31.8", "1.31.9")
n.cmd_nginx_upgrade()
check("手动入口真升级了也不自作主张重启", ["reboot"] not in calls)

calls = scenario("1.31.8", "1.31.9", nginx_t_rc=1)
n.cmd_nginx_upgrade(reboot_if_upgraded=True)
check("nginx -t 没过：不重启", ["reboot"] not in calls)

# ask_reboot：菜单转后台时带 NETOPT_AUTO_REBOOT=1，跑完直接重启不二次确认
reboots = []
n.run = lambda cmd, timeout=15, env_extra=None, text_input=None: reboots.append(cmd) or res(0)
n.time.sleep = lambda s: None
os.environ["NETOPT_AUTO_REBOOT"] = "1"
n.ask_reboot()
check("NETOPT_AUTO_REBOOT=1：不问直接重启", reboots == [["reboot"]])
del os.environ["NETOPT_AUTO_REBOOT"]
reboots.clear()
n.ask_reboot()   # 测试环境 stdin 非终端：应跳过、不重启
check("没标记 + 非终端：不重启", reboots == [])

print("ALL PASS" if bad == 0 else f"FAILURES: {bad}")
sys.exit(1 if bad else 0)
