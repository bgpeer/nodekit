#!/usr/bin/env python3
"""自建 DNS 第一次安装对齐 Emby「只填三样」（仓库主人 12/25：「dns第一次安装是不是也可以只填这三样，
  现在那些参数不是也是自动填进去的吗」）：域名 → 令牌 → 后台账号密码，装之前一次问完；
  密码留空随机生成；有存档令牌回车复用、粘新换掉（全机共用，醒目提醒）。"""
import os, io, sys, tempfile, contextlib, importlib.util
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)
def load():
    spec = importlib.util.spec_from_file_location("agh3", os.path.join(ROOT, "adguard-dns.py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m

tmp = tempfile.mkdtemp()
os.environ["HOME"] = tmp
a = load()
DOM = "dns.node.example"
IP = ".".join(["203", "0", "113", "7"])
a._public_ip = lambda: IP
a._flush_typeahead = lambda: None
CLOCK = [0.0]
a.time.monotonic = lambda: CLOCK[0]
ASK, PROMPTS = [], []
def fake_ask(p=""):
    PROMPTS.append(p); CLOCK[0] += 1.0
    return ASK.pop(0) if ASK else ""
a._ask = fake_ask

print("一、后台账号：装前问、密码留空随机")
check("有 _ask_admin_account", hasattr(a, "_ask_admin_account"))
if hasattr(a, "_ask_admin_account"):
    a._own_domain = lambda: DOM
    ASK[:] = ["", ""]
    with contextlib.redirect_stdout(io.StringIO()):
        creds = a._ask_admin_account(DOM)
    check(f"用户名回车 = 自建 DNS 域名、密码留空随机 16 位字母数字（{creds}）",
          creds and creds[0] == DOM and len(creds[1]) == 16 and creds[1].isalnum()
          and creds[1].lower() != DOM and creds[2] is True)
    ASK[:] = ["", "short", DOM, "Passw0rd!x"]
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        creds = a._ask_admin_account(DOM)
    check("手填太短 / 等于域名：重问，合格才收",
          creds == (DOM, "Passw0rd!x", False) and "至少 8 位" in buf.getvalue()
          and "别跟用户名 / 域名一样" in buf.getvalue())
    ASK[:] = ["", "n"]
    with contextlib.redirect_stdout(io.StringIO()):
        creds = a._ask_admin_account(DOM)
    check("输 n：返回 None（改用网页向导）", creds is None)
    a._own_domain = lambda: ""
    ASK[:] = ["", ""]
    with contextlib.redirect_stdout(io.StringIO()):
        creds = a._ask_admin_account("")
    check("没域名：用户名回车 = admin", creds and creds[0] == "admin")

print("二、存档令牌：回车复用、粘新换掉")
a.BGP_DIR = tmp
a.AGH_DOMAIN_FILE = f"{tmp}/agh.domain"
a.AGH_CERT_DIR = f"{tmp}/agh"
a.AGH_CRT, a.AGH_KEY = f"{tmp}/agh/agh.crt", f"{tmp}/agh/agh.key"
a._node_domain = lambda: "us.node.example"
a._resolve4 = lambda n: [IP]
a._wildcard_dns_check = lambda d: (True, "")
a._acme_has_record = lambda d: False
os.makedirs(f"{tmp}/.acme.sh", exist_ok=True)
open(f"{tmp}/.acme.sh/acme.sh", "w").write("")
CONF = f"{tmp}/.acme.sh/account.conf"
open(CONF, "w").write("SAVED_CF_Token='tok-old'\n")
ENV = []
def fake_issue(acme, dom, env=""):
    ENV.append(env); return True
a._issue_own_cert = fake_issue
def fake_sh(cmd, check=False):
    if "--install-cert" in cmd:
        os.makedirs(a.AGH_CERT_DIR, exist_ok=True)
        open(a.AGH_CRT, "w").write("AGH"); open(a.AGH_KEY, "w").write("AGHKEY")
    return ""
a.sh = fake_sh
ASK[:] = [DOM, ""]; PROMPTS.clear(); ENV.clear()
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    got = a._setup_own_domain()
check("有存档令牌也问一句：域名后紧跟令牌问、回车复用不传 env",
      got == DOM and ENV == [""] and len(PROMPTS) >= 2 and "域名" in PROMPTS[0]
      and "令牌" in PROMPTS[1] and "回车" in PROMPTS[1] and "复用" in PROMPTS[1])
ASK[:] = [DOM, "tok-new"]; ENV.clear()
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    got = a._setup_own_domain()
out = buf.getvalue()
check("粘新令牌：传 env 签发，屏上醒目提醒全机共用、新令牌要管全部区域",
      got == DOM and ENV and "tok-new" in ENV[0] and "共用" in out and "所有区域" in out)
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    a._cf_token_steps(DOM)
check("令牌步骤新版：设置入口、策略卡片铅笔、2/12、无过期时间",
      "设置 → API 令牌" in buf.getvalue() and "区域策略卡片铅笔" in buf.getvalue()
      and "2/12" in buf.getvalue() and "无过期时间" in buf.getvalue())

print("三、第一次装顺序：三样问完才下载，装完不再问账号")
a.os.geteuid = lambda: 0
SEQ = []
installed = [False]
a._installed = lambda: installed[0]
a._port_busy = lambda p: None
a._setup_own_domain = lambda: (SEQ.append("domain+token"), DOM)[1]
a._ask_admin_account = lambda dom="": (SEQ.append("account"), (DOM, "RandPass12345678", True))[1]
class R:
    returncode = 0
def fake_run(cmd, **k):
    SEQ.append("download"); installed[0] = True; return R()
a.subprocess.run = fake_run
a.time.sleep = lambda s: None
a._running = lambda: True
AUTO = []
a._auto_setup = lambda creds=None: (SEQ.append("auto"), AUTO.append(creds), True)[2]
a._first_setup = lambda: SEQ.append("wizard")
a._ensure_autoupd_cron = lambda: None
a._ensure_ipv6_listen = lambda: None
with contextlib.redirect_stdout(io.StringIO()):
    a.install()
check(f"域名+令牌 → 账号 → 下载 → 自动设置（{SEQ}）",
      SEQ == ["domain+token", "account", "download", "auto"]
      and AUTO == [(DOM, "RandPass12345678", True)])

print("四、_auto_setup 拿预先问好的账号：不再问、随机密码屏上显示并存一份")
b = load()
b._public_ip = lambda: IP
b._flush_typeahead = lambda: None
b._ask = lambda p="": (_ for _ in ()).throw(AssertionError("装完不该再问"))
GOT, SAVED, USED = [], [], []
def fake_api(path, body=None, port=None, timeout=5, auth=None):
    if path == "/control/install/configure":
        GOT.append(body); return 200, ""
    return 200, ""
b._agh_api = fake_api
b._pick_web_port = lambda avoid: 2646
b._agh_pw_save = lambda pw: SAVED.append(pw) or True
b._agh_apply_settings = lambda u, p, port=None: USED.append((u, p, port)) or True
b._usage = lambda port=None, head=None: None
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    r = b._auto_setup((DOM, "RandPass12345678", True))
check("configure 交的是预先问好的账号、密码存一份、屏上显示随机密码",
      r is True and GOT and GOT[0]["username"] == DOM and GOT[0]["password"] == "RandPass12345678"
      and SAVED == ["RandPass12345678"] and "RandPass12345678" in buf.getvalue()
      and USED == [(DOM, "RandPass12345678", 2646)])

print("ALL PASS" if not bad else f"{bad} 项没过"); sys.exit(1 if bad else 0)
