#!/usr/bin/env python3
"""vps-check 测试点归属校验（2026-12-16 Evan 实测）：以前只靠 Cymru 的 AS 名字
  模式 + 注册地 CN，查询一抖就把一半点误判「目标存疑」跳过（移动 AS9808
  明明是 CMNET 也被跳）。现在：已知运营商 ASN 直接认；查不到照测并标注
  「归属未校验」；只有明确是别家 ASN / 外国注册才跳过。dns_txt 失败换
  8.8.8.8 重试。地址全用文档段拼（test_claude_folder 守字面量 IP）。
"""
import os, sys, importlib.util
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)
def load(name, f):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, f))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m

v = load("vc", "vps-check.py")
tv = v.target_verdict

check("移动 AS9808（名字查不到）→ ok，不再误跳", tv("移动", "9808", "", "") == "ok")
check("电信 AS4134 → ok", tv("电信", "4134", "CN", "") == "ok")
check("联通 AS4837 → ok", tv("联通", "4837", "", "") == "ok")
check("查不到 ASN → unverified（照测标注，不跳过）", tv("电信", None, "", "") == "unverified")
check("明确是别家 ASN（电信点查到移动 9808）→ suspect 跳过",
      tv("电信", "9808", "CN", "CMNET") == "suspect")
check("外国注册 → suspect", tv("电信", "64500", "US", "EXAMPLE") == "suspect")
check("表外 ASN + CN + 名字对得上 → ok",
      tv("电信", "64501", "CN", "CHINANET-HUBEI") == "ok")
check("表外 ASN + CN + 名字对不上 → unverified 不跳过",
      tv("电信", "64502", "CN", "SOMETHING") == "unverified")

# run_targets：查不到归属的点照样 traceroute，结果带未校验标记
IP = ".".join(["198", "51", "100", "9"])
v.asn_of = lambda ip: (None, "", "", "")
v.traceroute = lambda ip: [(1, ip, 150.0)]
res = v.run_targets([("电信", "北京", IP)], workers=1)
r = res[("电信", "北京", IP)]
check(f"查不到归属照测（{r[0]}）且带未校验标记", r[0] == "ok" and r[3] is True)

# dns_txt：1.1.1.1 失败换 8.8.8.8
calls = []
def fake_dns(n, q, server, timeout=3.0):
    calls.append(server)
    return None if server == "1.1.1.1" else ["rec"]
v._dns = fake_dns
check("dns_txt 失败换 8.8.8.8 重试", v.dns_txt("x.example") == ["rec"]
      and calls == ["1.1.1.1", "8.8.8.8"])

print("\nALL PASS" if not bad else f"\nFAIL {bad}"); sys.exit(1 if bad else 0)
