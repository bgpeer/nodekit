#!/usr/bin/env python3
"""53 自动腾 + 主脚本令牌对齐（仓库主人 12/25：「这个腾出53为什么不让他自动腾出来
  还要我输入y」，选了「53 自动腾 + 主脚本令牌对齐，一起开 PR」）。

A. 私有 DNS 安装：53 被 systemd-resolved 占就自动腾、不再问；别的程序占保持警告不乱杀；
   空闲不动。自检后那两问是维护场景，不在这条里。
B. xy-installer 令牌跟 Emby / 私有 DNS 一个口径：步骤写选「所有区域」最省事（特定区域
   必须包括根域名）；四个入口（开节点专用域名 / 装泛域名证书 / 升级泛域名 / 换域名）
   有存档令牌也问一句回车复用、粘新换掉 + 全机共用提醒，粘新传给后续签发；
   没存档照旧步骤 + 粘贴，粘空取消。"""
import os, io, contextlib, importlib.util, tempfile
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)
def load(name, fn):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, fn))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m

tmp = tempfile.mkdtemp()
os.environ["HOME"] = tmp

print("一、53：安装时 systemd-resolved 占着就自动腾，不问")
a = load("agh53", "adguard-dns.py")
a.os.geteuid = lambda: 0
DOM = "dns.node.example"
def run_install(occupant):
    seq, prompts = [], []
    installed = [False]
    a._installed = lambda: installed[0]
    a._port_busy = lambda p: occupant if p == 53 else None
    a._setup_own_domain = lambda: DOM
    a._ask_admin_account = lambda dom="": (DOM, "RandPass12345678", True)
    a._ask = lambda p="": (prompts.append(p), "")[1]
    a._do_free53 = lambda: seq.append("free53")
    class R:
        returncode = 0
    def fake_run(cmd, **k):
        seq.append("download"); installed[0] = True; return R()
    a.subprocess.run = fake_run
    a.time.sleep = lambda s: None
    a._running = lambda: True
    a._auto_setup = lambda creds=None: True
    a._first_setup = lambda: seq.append("wizard")
    a._ensure_autoupd_cron = lambda: None
    a._ensure_ipv6_listen = lambda: None
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        a.install()
    return seq, prompts, buf.getvalue()

seq, prompts, out = run_install("systemd-resolve")
check(f"systemd-resolved 占：不问、自动腾、再下载（{seq}，问了 {prompts}）",
      seq == ["free53", "download"] and not prompts and "自动腾" in out)
seq, prompts, out = run_install("named")
check(f"别的程序占：警告不腾、不问 53（{seq}）",
      seq == ["download"] and "不是 systemd-resolved" in out
      and not any("53" in p for p in prompts))
seq, prompts, out = run_install(None)
check(f"53 空闲：不动不问（{seq}）", seq == ["download"] and not prompts)

print("二、xy-installer 令牌步骤：CF 新界面口径")
m = load("xy53", "xy-installer.py")
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    m._cf_token_steps("node.example")
out = buf.getvalue()
check("新版步骤：设置入口、策略卡片铅笔、2/12 核对、无过期时间、cfut_",
      "设置 → API 令牌" in out and "区域策略卡片铅笔" in out
      and "「特定区域」改成「所有区域」" in out and "2/12" in out
      and "无过期时间" in out and "cfut_" in out and "node.example" not in out
      and "①" in out and "⑥" in out
      and not any(__import__("re").match(r"\s*\d{1,2}\.\s", ln) for ln in out.splitlines()))

print("三、共用 helper：有存档回车复用 / 粘新换掉，没存档粘空取消")
ASK, PROMPTS = [], []
m._ask = lambda p="": (PROMPTS.append(p), ASK.pop(0) if ASK else "")[1]
check("有 _ask_cf_token", hasattr(m, "_ask_cf_token"))
if hasattr(m, "_ask_cf_token"):
    m._acme_has_cf = lambda: True
    ASK[:] = [""]; PROMPTS.clear(); buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        tok = m._ask_cf_token("node.example")
    check("有存档回车：复用（返回空串），屏上提醒全机共用",
          tok == "" and "共用" in buf.getvalue() and "所有区域" in buf.getvalue()
          and PROMPTS and "复用" in PROMPTS[-1])
    ASK[:] = ["tok-new"]
    with contextlib.redirect_stdout(io.StringIO()):
        tok = m._ask_cf_token("node.example")
    check("有存档粘新：返回新令牌", tok == "tok-new")
    m._acme_has_cf = lambda: False
    ASK[:] = ["tok-first"]
    with contextlib.redirect_stdout(io.StringIO()):
        tok = m._ask_cf_token("node.example")
    check("没存档粘贴：返回令牌", tok == "tok-first")
    ASK[:] = [""]
    with contextlib.redirect_stdout(io.StringIO()):
        tok = m._ask_cf_token("node.example")
    check("没存档粘空：返回 None（取消）", tok is None)

print("四、四个入口有存档也问：回车复用传空、粘新传新令牌")
PLANS = []
m._node_op_dispatch = lambda plan, fn=None: PLANS.append(plan)
m._acme_has_cf = lambda: True

# 1) 开节点专用域名
m._privdns_domain_ready = lambda: "node.example"
m.cert_names = lambda: []
m._name_covers = lambda names, n: False
m._privdns_public_free = lambda root: True
m._privdns_new_name = lambda root: "abc123." + root
m._cert_consumers = lambda: []
for ans, want in (("", ""), ("tok-new", "tok-new")):
    ASK[:] = [ans, "y"]; PLANS.clear(); buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m._privdns_domain_enable({"mode": "off", "name": ""}, "domain")
    check(f"节点专用域名：答 {ans!r} → plan 令牌 {want!r}，屏上有共用提醒",
          PLANS and PLANS[0].get("cf_token") == want and "共用" in buf.getvalue())

# 2) 装泛域名证书
m.cert_want_names = lambda dom, wild, emby="": [dom, "*." + dom]
m._cert_consumers = lambda: []
m.sub_offer_cert_domain = lambda: None
for ans, want in (("", ""), ("tok-new", "tok-new")):
    ASK[:] = ["node.example", "2", ans, "y"]; PLANS.clear(); buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.cert_install_flow({"exists": False, "emby_domain": ""})
    check(f"装泛域名证书：答 {ans!r} → plan 令牌 {want!r}",
          PLANS and PLANS[0].get("cf_token") == want and "共用" in buf.getvalue())

# 3) 升级泛域名
m.cert_issuer = lambda: "Let's Encrypt"
m._cert_left_text = lambda s: "60 天"
for ans, want in (("", ""), ("tok-new", "tok-new")):
    ASK[:] = ["1", ans, "y"]; PLANS.clear(); buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.cert_upgrade_flow({"domain": "node.example", "emby_domain": "",
                             "emby_shared": True, "names": [], "secs": 1})
    check(f"升级泛域名：答 {ans!r} → plan 令牌 {want!r}",
          PLANS and PLANS[0].get("cf_token") == want and "共用" in buf.getvalue())

# 4) 换域名（证书盖不住才问；盖得住不问保持不变）
m.node_domain = lambda: "old.example"
m.public_ip = lambda: ".".join(["203", "0", "113", "7"])
m._agh_shares_node = lambda dom: False
m._other_service_names = lambda: set()
m.domain_uses = lambda i=None: []
m._domain_record_plan = lambda rows, old, new: []
m._domain_targets = lambda old: []
m._domain_switch_notice = lambda new: []
m.AGH_DOMAIN_FILE = os.path.join(tmp, "no-agh-domain")
for ans, want in (("", ""), ("tok-new", "tok-new")):
    ASK[:] = ["new.example", ans, "yes"]; PLANS.clear(); buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.cert_change_domain_flow({"emby_domain": "", "emby_shared": False})
    check(f"换域名：答 {ans!r} → plan 令牌 {want!r}",
          PLANS and PLANS[0].get("cf_token") == want and "共用" in buf.getvalue())
m._name_covers = lambda names, n: True
ASK[:] = ["new.example", "yes"]; PLANS.clear(); PROMPTS.clear()
with contextlib.redirect_stdout(io.StringIO()):
    m.cert_change_domain_flow({"emby_domain": "", "emby_shared": False})
check("换域名证书已盖住：不问令牌",
      PLANS and PLANS[0].get("cf_token") == ""
      and not any("Token" in p or "令牌" in p for p in PROMPTS))

print("五、没存档照旧：粘空取消，一个字节不动")
m._acme_has_cf = lambda: False
m._name_covers = lambda names, n: False
ASK[:] = ["node.example", "2", ""]; PLANS.clear(); buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    m.cert_install_flow({"exists": False, "emby_domain": ""})
check("装泛域名没存档粘空：取消、不派活",
      not PLANS and "没填 Token" in buf.getvalue())

print(f"\n{'全部通过' if not bad else str(bad) + ' 项失败'}")
raise SystemExit(1 if bad else 0)
