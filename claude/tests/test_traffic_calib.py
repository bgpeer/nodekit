#!/usr/bin/env python3
"""流量校准失败修复（2026-12-15 实机）：vnstat 没装好/数据库没就绪时校准直接失败，
面板退回内核计数，重启就清零。现在校准前先自愈 vnstat（装包+起服务+加网卡），
实在起不来也先把机房读数存下当本周期已用量，面板照样按周期显示。
"""
import os, sys, json, tempfile, importlib.util
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)
spec = importlib.util.spec_from_file_location("xy", os.path.join(ROOT, "xy-installer.py"))
x = importlib.util.module_from_spec(spec); spec.loader.exec_module(x)

tmp = tempfile.mkdtemp()
x.BGP_DIR = tmp          # CI 上 /etc 不可写，traffic_setup 的 makedirs(BGP_DIR) 会炸
x.TRAFFIC_FILE = os.path.join(tmp, "traffic.json")
x._main_iface = lambda: "eth0"

# vnstat 完全不可用：校准仍应存下机房读数
x.have = lambda c: False
x.sh = lambda cmd, check=True: ""
answers = iter(["22", "500", "1", "466.38"])
x._ask = lambda p="": next(answers)
x.traffic_setup()
cfg = json.load(open(x.TRAFFIC_FILE))
check("vnstat 不可用时校准值也存下", cfg.get("calib_bytes") == int(466.38 * 1024 ** 3))
check("校准周期已记录", bool(cfg.get("calib_cycle")))

line = x.traffic_line()
check("没 vnstat 时面板按校准值显示周期用量", "本周期已用" in line and "466" in line)

# vnstat 自愈：装包后 json 能读就返回 True
state = {"installed": False}
x.have = lambda c: state["installed"] if c == "vnstat" else True
def fake_sh(cmd, check=True):
    if "apt-get install" in cmd:
        state["installed"] = True
    if "--json" in cmd:
        if not state["installed"]:
            return ""
        return json.dumps({"interfaces": [{"traffic": {"day": [
            {"date": {"year": 2026, "month": 12, "day": 15}, "rx": 100, "tx": 200}]}}]})
    return ""
x.sh = fake_sh
check("_ensure_vnstat 能装好并读到数据", x._ensure_vnstat() is True)

# 设了套餐但没校准、vnstat 没数据：流量行不能整行消失，退回内核计数
import builtins
real_open = builtins.open
json.dump({"reset_day": 22, "quota_gb": 500.0, "mode": "sum"}, real_open(x.TRAFFIC_FILE, "w"))
x.have = lambda c: False
x._vnstat_stats = lambda iface: None
x._vnstat_bg_install = lambda: None
class FakeF:
    def read(self): return "1073741824"
x.__dict__["open"] = lambda path, *a, **k: FakeF() if "/sys/class/net/" in str(path) else real_open(path, *a, **k)
line = x.traffic_line()
check("没校准没 vnstat 时仍有流量行（内核计数兜底）", "流量(开机以来)" in line)

print("ALL PASS" if bad == 0 else f"FAILURES: {bad}")
sys.exit(1 if bad else 0)
