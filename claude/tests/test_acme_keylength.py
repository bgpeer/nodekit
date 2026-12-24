#!/usr/bin/env python3
"""acme.sh 3.1.8 起拒签 P-256 证书（2026-12-10 真机：装 Hysteria2 节点在 ensure_acme
  抛 "acme 签发失败"，acme.sh 原文 "--keylength ec-256 is no longer recommended"，
  域名解析和 80 端口都没问题）。钉住：仓库里所有 acme.sh 签发/续期命令都用
  --keylength ec-384（Let's Encrypt 2026-12-03 起建议新 ECDSA 证书默认 P-384），
  --install-cert 的 --ecc 不动（P-384 仍是 ECC）。
"""
import os, re, sys, io, types, tempfile, contextlib, importlib.util
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, path))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod

tmp = tempfile.mkdtemp()
quiet = lambda: contextlib.redirect_stdout(io.StringIO())
DOM = "node.zone.example"          # 假域名（.example 后缀，claude/ 里不留真域名）
WILD = "*." + DOM

# 一、源码级：三份脚本里不再出现 --keylength ec-256，签发处都是 ec-384
EXPECT = {"xy-installer.py": 7, "adguard-dns.py": 4, "media-stack.py": 1}
for f, n in EXPECT.items():
    src = open(os.path.join(ROOT, f), encoding="utf-8").read()
    check(f"{f}：没有 --keylength ec-256", "--keylength ec-256" not in src)
    check(f"{f}：{n} 处签发/续期命令都用 --keylength ec-384",
          len(re.findall(r"--keylength ec-384", src)) == n)
    check(f"{f}：--install-cert 仍是 --ecc（P-384 仍是 ECC）",
          "--install-cert" in src and "--ecc" in src)

# 二、xy-installer ensure_acme（真机故障点）：standalone 和泛域名 DNS-01 两条路
x = load("xy", "xy-installer.py")
HOME = f"{tmp}/home"
os.makedirs(f"{HOME}/.acme.sh")
os.environ["HOME"] = HOME
open(f"{HOME}/.acme.sh/acme.sh", "w").write("#!/bin/sh\n")
x.ACME_CRT, x.ACME_KEY = f"{tmp}/crt.pem", f"{tmp}/key.pem"
x.G["domain"], x.G["email"], x.G["nginx"] = DOM, "", ""
x.cert_covers = lambda p, d: False
x.have = lambda b: True
x._privdns_root = lambda: ""
x.port_free = lambda port, proto="tcp": True
x.fw_allow = lambda *a, **k: None
x._acme_install_cert = lambda acme: None
x.save_cert_meta = lambda **kw: None
x.sh = lambda cmd, check=True: ""
RUNS = []
def fake_run(cmd, *a, **kw):
    RUNS.append(cmd)
    return types.SimpleNamespace(returncode=0, stdout="Cert success", stderr="")
x.subprocess.run = fake_run

x._wildcard_wanted = lambda: (False, "")
x._acme_has_cf = lambda: False
RUNS.clear()
with quiet():
    crt, key, insec = x.ensure_acme()
check("ensure_acme standalone：签发命令用 --keylength ec-384",
      RUNS and "--keylength ec-384" in RUNS[-1] and "--keylength ec-256" not in RUNS[-1]
      and "--standalone" in RUNS[-1] and f"-d {DOM}" in RUNS[-1])
check("ensure_acme standalone：走完返回证书路径、不抛错", (crt, key) == (x.ACME_CRT, x.ACME_KEY) and insec is False)

x._wildcard_wanted = lambda: (True, "自建 DNS 跟节点共用这张证书")
x._acme_has_cf = lambda: True
RUNS.clear()
with quiet():
    x.ensure_acme()
check("ensure_acme 泛域名 DNS-01：签发命令用 --keylength ec-384、带 *.域名",
      RUNS and "--keylength ec-384" in RUNS[-1] and "--keylength ec-256" not in RUNS[-1]
      and "--dns dns_cf" in RUNS[-1] and f"-d '{WILD}'" in RUNS[-1])

# 三、adguard-dns _issue_attempt：自建 DNS 自己那张证书（DNS-01）
a = load("agh", "adguard-dns.py")
ARUNS = []
def fake_run_a(cmd, *a, **kw):
    ARUNS.append(cmd)
    return types.SimpleNamespace(returncode=0, stdout="Cert success", stderr="")
a.subprocess.run = fake_run_a
ok, _out = a._issue_attempt("/acme.sh", DOM, "")
check("adguard-dns _issue_attempt：签发命令用 --keylength ec-384",
      ARUNS and "--keylength ec-384" in ARUNS[-1] and "--keylength ec-256" not in ARUNS[-1]
      and "--dns dns_cf" in ARUNS[-1] and f"-d '*.{DOM}'" in ARUNS[-1])
check("adguard-dns _issue_attempt：签发成功返回 True", ok is True)

# 四、media-stack issue_cert：Emby 底座泛域名证书（DNS-01）
m = load("ms", "media-stack.py")
m.acme_bin = lambda: "/acme.sh"
MRUNS = []
def fake_run_m(cmd, *a, **kw):
    MRUNS.append(cmd)
    if "install-cert" in cmd:
        open(f"{tmp}/emby.crt", "w").write("-----BEGIN CERTIFICATE-----\nx\n-----END CERTIFICATE-----\n")
        open(f"{tmp}/emby.key", "w").write("-----BEGIN PRIVATE KEY-----\nx\n-----END PRIVATE KEY-----\n")
    return types.SimpleNamespace(returncode=0, stdout="", stderr="")
m.subprocess.run = fake_run_m
with quiet():
    ok = m.issue_cert(DOM, f"{tmp}/emby.crt", f"{tmp}/emby.key", "")
issue_cmd = MRUNS[0] if MRUNS else ""
check("media-stack issue_cert：签发命令用 --keylength ec-384",
      "--keylength ec-384" in issue_cmd and "--keylength ec-256" not in issue_cmd
      and "--dns dns_cf" in issue_cmd and f"-d '*.{DOM}'" in issue_cmd)
check("media-stack issue_cert：签发+安装走完返回 True", ok is True)

print("ALL PASS" if bad == 0 else f"FAILURES: {bad}")
sys.exit(1 if bad else 0)
