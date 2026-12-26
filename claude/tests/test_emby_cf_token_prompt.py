#!/usr/bin/env python3
"""Emby 装证书：填域名后下一步拿 Token、步骤写全（2026-12-25 真机：
存的 Token 只选了别的区域，静默复用 invalid domain，用户找不到填口）。"""
import os, io, contextlib, importlib.util
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location("ms", os.path.join(ROOT, "media-stack.py"))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)

src = open(os.path.join(ROOT, "media-stack.py")).read()
check("安装与换域名都走 ask_cf_token", src.count("ask_cf_token(") >= 3)
check("不再静默复用", "直接复用，不用再建 Token" not in src)
check("签发报错不吞", "原始报错" in src and "invalid domain" in src)
check("坏证书不写 nginx", "没有有效证书" in src)

m.acme_has_cf_creds = lambda: True
m.ask = lambda p, d="": ""
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    m.ask_cf_token("ys.example.com")
out = buf.getvalue()
check("步骤新版：设置入口、策略卡片铅笔、2/12、无过期时间、cfut_",
      "设置 → API 令牌" in out and "区域策略卡片铅笔" in out and "2/12" in out
      and "无过期时间" in out and "cfut_" in out and "①" in out
      and not any(__import__("re").match(r"\s*\d{1,2}\.\s", ln) for ln in out.splitlines()))
check("已有凭据给回车复用/粘新换掉", "回车复用" in out)
print("FAIL" if bad else "OK")
raise SystemExit(1 if bad else 0)
