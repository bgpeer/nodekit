#!/usr/bin/env python3
"""acme 签发失败自动重试一次（2026-12-24 真机：验证 Success、订单已
finalize，下载证书 Signing failed 整装回滚，原样重装成功）。"""
import os, importlib.util
from types import SimpleNamespace
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location("xy", os.path.join(ROOT, "xy-installer.py"))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)

m.time.sleep = lambda s: None
seq = []
def fake_run(cmd, **k):
    seq.append(cmd)
    if len(seq) == 1:
        return SimpleNamespace(returncode=1, stdout="Signing failed", stderr="")
    return SimpleNamespace(returncode=0, stdout="Cert success", stderr="")
m.subprocess.run = fake_run
r, out, skipped = m._acme_issue("acme --issue -d example.com")
check("第一次失败后自动重试并成功", len(seq) == 2 and r.returncode == 0)

seq.clear()
m.subprocess.run = lambda cmd, **k: (seq.append(cmd),
    SimpleNamespace(returncode=0, stdout="Cert success", stderr=""))[1]
r, out, skipped = m._acme_issue("acme --issue -d example.com")
check("第一次成功不重试", len(seq) == 1 and r.returncode == 0)

seq.clear()
m.subprocess.run = lambda cmd, **k: (seq.append(cmd),
    SimpleNamespace(returncode=2, stdout="Skipping", stderr=""))[1]
r, out, skipped = m._acme_issue("acme --issue -d example.com")
check("跳过续期不重试", len(seq) == 1 and skipped)

seq.clear()
m.subprocess.run = lambda cmd, **k: (seq.append(cmd),
    SimpleNamespace(returncode=1, stdout="Signing failed", stderr=""))[1]
r, out, skipped = m._acme_issue("acme --issue -d example.com")
check("两次都失败只重试一次、如实返回失败", len(seq) == 2 and r.returncode == 1)

print("FAIL" if bad else "OK")
raise SystemExit(1 if bad else 0)
