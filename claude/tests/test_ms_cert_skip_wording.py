#!/usr/bin/env python3
"""media-stack issue_cert：acme.sh「跳过续期」不是失败，别误报「签发未成功」。

2026-12-25 真机：重装 Emby 时已有泛域名证书未到期，acme --issue 输出
Domains not changed / Skipping. Next renewal time … 返回非 0，脚本打了
「签发未成功」+ invalid domain 警告，随后证书装好、nginx 生效、能用——
纯误报。xy-installer _acme_issue / adguard _issue_attempt 早就认 skip，
media-stack 这份没跟上。
"""
import contextlib
import importlib.util
import io
import os
import sys
import tempfile
import types

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
bad = 0


def check(name, cond):
    global bad
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        bad += 1


def load(name, fn):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, fn))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


DOM = "example.com"
tmp = tempfile.mkdtemp()
m = load("ms_skip", "media-stack.py")
m.acme_bin = lambda: "/acme.sh"


def run_issue(issue_rc, issue_out):
    """issue_cert 跑一遍：--issue 给定返回码/输出，--install-cert 永远成功并写假 PEM。"""
    def fake_run(cmd, *a, **kw):
        if "install-cert" in cmd:
            open(f"{tmp}/emby.crt", "w").write(
                "-----BEGIN CERTIFICATE-----\nx\n-----END CERTIFICATE-----\n")
            open(f"{tmp}/emby.key", "w").write(
                "-----BEGIN PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----\n")
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")
        return types.SimpleNamespace(returncode=issue_rc, stdout=issue_out, stderr="")
    m.subprocess.run = fake_run
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        ok = m.issue_cert(DOM, f"{tmp}/emby.crt", f"{tmp}/emby.key", "")
    return ok, buf.getvalue()


# 一、跳过续期：已有证书未到期
ok, out = run_issue(2, "Domains not changed.\n"
                       "Skipping. Next renewal time is: 2027-02-23T08:04:19Z\n"
                       "Add '--force' to force renewal.")
check("跳过续期：仍走 install-cert 并返回 True", ok is True)
check("跳过续期：打已有证书未到期、跳过签发的说法", "未到期" in out and "跳过签发" in out)
check("跳过续期：不打「签发未成功」", "签发未成功" not in out)
check("跳过续期：不打 invalid domain 警告", "invalid domain" not in out)

# 二、真失败：invalid domain 原警告保留
ok, out = run_issue(1, "invalid domain")
check("真失败：install-cert 成功仍返回 True（已有证书兜底不变）", ok is True)
check("真失败：保留「签发未成功」+ 原始报错", "签发未成功" in out and "invalid domain" in out)
check("真失败：保留 Token 区域范围提示", "区域范围" in out)

print("ALL PASS" if bad == 0 else f"FAILURES: {bad}")
sys.exit(1 if bad else 0)
