#!/usr/bin/env python3
"""一键网络优化转后台跑（2026-12-14 仓库主人确认）：
优化期间改队列/offload、重启 nginx 都会掐断 SSH，前台子进程收到 SIGHUP
死在半路。钉住：档位 1/2/3 的完整优化以独立会话后台跑（start_new_session、
stdin 掐掉、输出进日志、前台跟日志），档位环境变量照常传；派不出去时退回
前台跑；--check 这类只读/交互路径仍在前台。
"""
import os, sys, inspect, subprocess, importlib.util
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)

spec = importlib.util.spec_from_file_location("xy", os.path.join(ROOT, "xy-installer.py"))
xy = importlib.util.module_from_spec(spec); spec.loader.exec_module(xy)

xy.ensure_remote_script = lambda url, local: True
xy._log_size = lambda p: 0
followed = []
xy._follow_log = lambda *a, **k: followed.append((a, k)) or True
child_calls = []
xy._run_child = lambda cmd, **k: child_calls.append(cmd)

popen_calls = []
class FakePopen:
    def __init__(self, cmd, **kw):
        popen_calls.append((cmd, kw))
xy.subprocess.Popen = FakePopen

# 一、档位优化：后台独立会话跑，环境变量照传，前台跟日志
xy._run_net_optimize(env_extra={"ADAPTIVE_QOS_MODE": "fixed_cake"}, detach=True)
check("后台派出去了（Popen 调了一次）", len(popen_calls) == 1)
cmd, kw = popen_calls[0] if popen_calls else ("", {})
check("独立会话（SSH 断了 SIGHUP 打不到）", kw.get("start_new_session") is True)
check("stdin 掐掉（后台不等人输入）", kw.get("stdin") == subprocess.DEVNULL)
check("档位环境变量照传", (kw.get("env") or {}).get("ADAPTIVE_QOS_MODE") == "fixed_cake")
check("带自动重启标记（菜单已确认，不二次问）", (kw.get("env") or {}).get("NETOPT_AUTO_REBOOT") == "1")
check("命令跑的是 net-optimize 本地缓存", xy.NETOPT_LOCAL in cmd)
check("输出进日志且带结束标记",
      xy.NETOPT_RUN_LOG in cmd and xy.NETOPT_DONE_MARK in cmd)
check("前台跟日志", len(followed) == 1)
check("没有退回前台跑", child_calls == [])

# 二、派不出去：退回前台，宁可断线也不能不跑
def boom(cmd, **kw):
    raise OSError("nope")
xy.subprocess.Popen = boom
xy._run_net_optimize(detach=True)
check("派不出去时退回前台跑", len(child_calls) == 1)

# 三、--check 只读路径仍在前台
child_calls.clear(); popen_calls.clear()
xy.subprocess.Popen = FakePopen
xy._run_net_optimize("--check")
check("--check 在前台跑", len(child_calls) == 1 and "--check" in child_calls[0])
check("--check 不转后台", popen_calls == [])

# 四、菜单档位 1/2/3 都走后台
menu_src = inspect.getsource(xy.net_optimize_menu)
check("菜单三档都传 detach=True", menu_src.count("detach=True") == 3)

print("ALL PASS" if bad == 0 else f"FAILURES: {bad}")
sys.exit(1 if bad else 0)
