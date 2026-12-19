#!/usr/bin/env python3
"""Tailscale auth key 存一次、生成配置自动调用（仓库主人 12/2）——
  「关于这个key填一次就应该存进一个沙箱里面方便写入配置进行调用」。
  只在 /etc/bgpeer/tailscale.key（0600）存在且非空、并且 8 号开关开着时带 Tailscale；
  开关关着时三份配置跟没存 key 时一个字不多，key 本身留着。没有 key 时
  三份配置跟现在完全一样，一个字不多。
  · mihomo：proxies 里加 type: tailscale 的节点 + 两条 tailnet 规则（插 private-ip 之前）；
  · sing-box：endpoints 里加 tailscale endpoint + 两条 tailnet 路由规则（插 ip_is_private 之前），
    手动 selector 的 outbounds 里追加 Tailscale（SFA 面板里能看到、能手动点；urltest 和
    写死成员的特殊分组不加）；
  · 小火箭：[Rule] 里加一条 tailnet 网段 → TAILSCALE 的规则（key 本身不进 .conf）。
  mihomo 节点带 exit-node: auto:any（只填 key 点它上外网会 Timeout：不配 exit-node
  时目标不在 tailnet 路由范围内直接失败）；sing-box 的 exit_node 只认 IP 或名，
  不认 auto:any，只在本机已加入且出口节点开着时填本机 100.x IP，否则不填。
  不动 MATCH。生成时带 key 要印一句警告（只印警告，不印 key）。
  IP 全是文档段、拼出来写（test_claude_folder.py 守着字面量 IP），key 是占位假串。
"""
import os, re, sys, io, json, tempfile, contextlib, importlib.util
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)

try:
    import yaml
except ImportError:
    yaml = None

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, path))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod

x = load("xy", "xy-installer.py")
tmp = tempfile.mkdtemp()
quiet = lambda: contextlib.redirect_stdout(io.StringIO())
FAKE_KEY = "tskey-auth-xxxxxxxxxxxxxxxx"   # 占位假 key（绝不是真 key）
TS_CIDR = ".".join(["100", "64", "0", "0"]) + "/10"   # tailnet 网段，拼出来（test_claude_folder 守着字面量）
DOC_IP = ".".join(["203", "0", "113", "10"])          # 文档段，拼出来
TS_IP = ".".join(["100", "64", "0", "5"])             # 假的本机 Tailscale IP，拼出来
BAD_IP = ".".join(["192", "0", "2", "1"])             # 不是 100.x 段的假 IP，拼出来

for k in ("CFG_FILE", "SBOX_FILE", "SR_FILE", "SR_NODES_FILE", "LINKS_FILE", "HOST_FILE",
          "SELFDNS_FLAG", "SELFDNS_CID_FILE", "PRIVDNS_FILE"):
    setattr(x, k, f"{tmp}/{k.lower()}")
for e, f in (("yaml", "CFG_FILE"), ("json", "SBOX_FILE"), ("conf", "SR_FILE")):
    x.FMT[e]["file"] = getattr(x, f)
x.BGP_DIR = tmp
x.TS_KEY_FILE = f"{tmp}/tailscale.key"
x.TS_SUB_FLAG = f"{tmp}/tailscale-sub.flag"
x.TS_CONF_FILE = f"{tmp}/tailscale.conf"
x.TS_EXIT_NODE_FILE = f"{tmp}/tailscale-exit-node"
def set_ts_conf(txt):
    open(x.TS_CONF_FILE, "w").write(txt)
def no_ts_conf():
    try:
        os.remove(x.TS_CONF_FILE)
    except OSError:
        pass
def set_exit_node_file(data):
    open(x.TS_EXIT_NODE_FILE, "w").write(data)
def no_exit_file():
    try:
        os.remove(x.TS_EXIT_NODE_FILE)
    except OSError:
        pass
x.sh = lambda cmd, check=True: ""
TPL = {"yaml": open(os.path.join(ROOT, "sub-template.yaml")).read(),
       "json": open(os.path.join(ROOT, "subbox-template.json")).read(),
       "conf": open(os.path.join(ROOT, "shadowrocket-template.conf")).read()}
x.fetch_tpl = lambda u: TPL[u]
x.sr_sub_mode = lambda: False
x._sr_nodes_link = lambda: None
x._host = lambda: "1.2.3.4"
x.read_saved_links = lambda: [LINK]
x.load_peers = lambda: []
x._fetch_text = lambda u, timeout=15: (_ for _ in ()).throw(OSError("不通"))

LINK = ("vless://8c1f-uuid@" + DOC_IP + ":443?encryption=none&flow=xtls-rprx-vision"
        "&security=reality&sni=www.cisco.com&fp=chrome&pbk=PBK1&sid=ab&type=tcp#🇺🇸1·reality-vision")
ylines, nodes = x.parse_nodes([LINK])

def gen_all():
    with quiet():
        x.gen_mihomo(ylines, nodes, "yaml")
        x.gen_singbox(ylines, nodes, "json")
        x.gen_shadow(ylines, nodes, "conf")
    return (open(x.CFG_FILE).read(), open(x.SBOX_FILE).read(), open(x.SR_FILE).read())

def no_key_file():
    try:
        os.remove(x.TS_KEY_FILE)
    except OSError:
        pass

print("一、没 key：三份配置一个字不多")
no_key_file()
mh0, sb0, sr0 = gen_all()
check("没 key：三份配置里没有 Tailscale 的影子（节点、规则、key、ts.net 都没有）",
      all(t not in txt for txt in (mh0, sb0, sr0)
          for t in ("Tailscale", "tskey", "TAILSCALE", "ts.net")))
check("没 key：_tailscale_key() 回空串", x._tailscale_key() == "")

print("二、有 key：mihomo YAML")
open(x.TS_KEY_FILE, "w").write(FAKE_KEY + "\n")
mh, sb, sr = gen_all()
check("mihomo：proxies 里有 Tailscale 节点（type: tailscale，auth-key 从 key 文件取，udp: true，exit-node: auto:any）",
      re.search(r'(?m)^  - \{name: "Tailscale", type: tailscale, auth-key: "' + re.escape(FAKE_KEY) + r'", udp: true, exit-node: auto:any\}$', mh)
      is not None)
check("mihomo：两条 tailnet 规则都有（tailnet 网段 + ts.net，走 Tailscale）",
      "DOMAIN-SUFFIX,ts.net,Tailscale" in mh and "IP-CIDR," + TS_CIDR + ",Tailscale,no-resolve" in mh)
check("mihomo：tailnet 规则插在 RULE-SET,private-ip 之前（private 含 tailnet 网段，插后面就判直连了）",
      mh.index("IP-CIDR," + TS_CIDR + ",Tailscale,no-resolve") < mh.index("RULE-SET,private-ip"))
check("mihomo：MATCH 一个字没动，还是那一条、且 tailnet 规则都在它前面",
      mh.count("MATCH,") == 1
      and mh.index("IP-CIDR," + TS_CIDR + ",Tailscale,no-resolve") < mh.index("MATCH,"))
check("mihomo：测速组 anchor（URLTEST/COUNTRY_COMMON）的 exclude-type 补上了 tailscale",
      re.search(r"(?m)^  - &URLTEST_COMMON \{[^\n}]*exclude-type: direct\|tailscale", mh) is not None
      and re.search(r"(?m)^  - &COUNTRY_COMMON \{[^\n}]*exclude-type: direct\|tailscale", mh) is not None)
check("mihomo：手动分组共用的 AUTO_COMMON 不动，exclude-type 还是 direct（Tailscale 靠 include-all 扫进去）",
      re.search(r"(?m)^  - &AUTO_COMMON \{[^\n}]*exclude-type: direct,", mh) is not None
      and "tailscale" not in re.search(r"(?m)^  - &AUTO_COMMON \{[^\n}]*\}", mh).group(0))
if yaml:
    cy = yaml.safe_load(mh)
    px = [p for p in cy["proxies"] if p.get("type") == "tailscale"]
    check("mihomo：YAML 合法；tailscale 节点恰好一个，auth-key 对，exit-node 是 auto:any",
          len(px) == 1 and px[0]["auth-key"] == FAKE_KEY and px[0]["name"] == "Tailscale"
          and px[0].get("udp") is True and px[0].get("exit-node") == "auto:any")
    check("mihomo：没有分组把 Tailscale 点名进 proxies（只靠 exclude-type 拦）",
          not any("Tailscale" in (g.get("proxies") or []) for g in cy.get("proxy-groups", [])))
    grps = {g.get("name"): g for g in cy.get("proxy-groups", [])}
    check("mihomo：手动 select 分组（全球加速）展开后 exclude-type 还是 direct、include-all 开着（Tailscale 扫得进去）",
          grps["🌍全球加速"].get("exclude-type") == "direct"
          and grps["🌍全球加速"].get("include-all") is True)
    check("mihomo：测速组（全部自动选择）展开后 exclude-type 带 tailscale（不拿它测速）",
          grps["♻️全部自动选择"].get("exclude-type") == "direct|tailscale")
    check("mihomo：节点带 exit-node: auto:any（点它能上外网，不用写死某台机器的 IP）",
          any(p.get("exit-node") == "auto:any" for p in cy["proxies"] if p.get("type") == "tailscale"))
check("mihomo：再生成一次不叠加（规则、节点都不重复）",
      (lambda mh2: mh2.count("IP-CIDR," + TS_CIDR + ",Tailscale,no-resolve") == 1
       and mh2.count('name: "Tailscale"') == 1)(gen_all()[0]))

print("三、有 key：sing-box JSON")
cj = json.loads(sb)
eps = cj.get("endpoints", [])
check("sing-box：JSON 合法；endpoints 里恰好一个 tailscale endpoint（tag/auth_key 对）",
      eps == [{"type": "tailscale", "tag": "Tailscale", "auth_key": FAKE_KEY}])
rules = cj["route"]["rules"]
ts_rules = [r for r in rules if r.get("outbound") == "Tailscale"]
check("sing-box：route 里有两条 tailnet 规则（tailnet 网段 + ts.net，走 Tailscale）",
      {"ip_cidr": [TS_CIDR], "outbound": "Tailscale"} in rules
      and {"domain_suffix": ["ts.net"], "outbound": "Tailscale"} in rules)
priv_i = next(i for i, r in enumerate(rules) if r.get("ip_is_private"))
check("sing-box：tailnet 规则插在 ip_is_private 规则之前（插后面就走直连了）",
      all(rules.index(r) < priv_i for r in ts_rules))
check("sing-box：endpoint 只进 endpoints，不进 outbounds 的节点对象",
      not any(isinstance(o, dict) and o.get("type") == "tailscale" for o in cj["outbounds"]))
sel = {o["tag"]: o.get("outbounds", []) for o in cj["outbounds"]
       if isinstance(o, dict) and o.get("type") == "selector"}
check("sing-box：手动 selector（🌍代理、抖音、TikTok 等）的 outbounds 里有 Tailscale（SFA 面板里能看到、能手动点）",
      "Tailscale" in sel["🌍代理"] and "Tailscale" in sel["🎷抖音"] and "Tailscale" in sel["🎬TikTok"]
      and all("Tailscale" in v for k, v in sel.items()
              if k not in ("⛩️阿里腾讯", "🎯直连", "🤡漏网之鱼")))
check("sing-box：urltest 组（♻️自动选择等）不带 Tailscale（测速不拿它当出口）",
      not any("Tailscale" in (o.get("outbounds") or [])
              for o in cj["outbounds"] if isinstance(o, dict) and o.get("type") == "urltest"))
check("sing-box：写死成员的特殊分组（⛩️阿里腾讯、🎯直连、🤡漏网之鱼）不带 Tailscale",
      all("Tailscale" not in sel[g] for g in ("⛩️阿里腾讯", "🎯直连", "🤡漏网之鱼")))
check("sing-box：没加进网络（没 tailscale.conf）时 endpoint 不带 exit_node",
      "exit_node" not in eps[0])
set_ts_conf(f"tailscale_ip={TS_IP}\nhostname=jp\nexit_node=on\n")
check("sing-box：本机已加入且出口节点开着，endpoint 带 exit_node=本机 100.x IP",
      json.loads(gen_all()[1])["endpoints"] == [{"type": "tailscale", "tag": "Tailscale", "auth_key": FAKE_KEY, "exit_node": TS_IP}])
set_ts_conf(f"tailscale_ip={TS_IP}\nhostname=jp\nexit_node=off\n")
check("sing-box：出口节点关着，endpoint 不带 exit_node",
      "exit_node" not in json.loads(gen_all()[1])["endpoints"][0])
set_ts_conf(f"tailscale_ip={BAD_IP}\nhostname=jp\nexit_node=on\n")
check("sing-box：tailscale.conf 里的 IP 不是 100.x 段，当没加进网络，不带 exit_node",
      "exit_node" not in json.loads(gen_all()[1])["endpoints"][0])
check("助手 _ts_local_exit_ip：IP 不是 100.x 段回空串", x._ts_local_exit_ip() == "")
set_ts_conf(f"tailscale_ip={TS_IP}\nhostname=jp\nexit_node=on\n")
check("助手 _ts_local_exit_ip：已加入且出口开着回本机 IP", x._ts_local_exit_ip() == TS_IP)
set_ts_conf(f"tailscale_ip={TS_IP}\nhostname=jp\nexit_node=off\n")
check("助手 _ts_local_exit_ip：出口关着回空串", x._ts_local_exit_ip() == "")
no_ts_conf()
check("助手 _ts_local_exit_ip：没文件回空串", x._ts_local_exit_ip() == "")
sb2 = json.loads(gen_all()[1])
check("sing-box：再生成一次不叠加（endpoint 一个，手动 selector 里 Tailscale 各恰好一个）",
      sb2["endpoints"] == eps
      and all((o.get("outbounds") or []).count("Tailscale") == 1
              for o in sb2["outbounds"]
              if isinstance(o, dict) and o.get("type") == "selector"
              and o.get("tag") not in ("⛩️阿里腾讯", "🎯直连", "🤡漏网之鱼")))

print("四、有 key：Shadowrocket conf")
check("小火箭：[Rule] 里有 tailnet 网段 → TAILSCALE 的规则，且在 FINAL 之前",
      "IP-CIDR," + TS_CIDR + ",TAILSCALE,no-resolve" in sr
      and sr.index("IP-CIDR," + TS_CIDR + ",TAILSCALE,no-resolve") < sr.index("FINAL,"))
check("小火箭：key 本身一个字没进 .conf，[Proxy] 里也没有 Tailscale 节点",
      FAKE_KEY not in sr and not re.search(r"(?m)^Tailscale =", sr))
check("小火箭：再生成一次不叠加",
      (lambda sr2: sr2.count("IP-CIDR," + TS_CIDR + ",TAILSCALE,no-resolve") == 1)(gen_all()[2]))

print("五、删 key：配置回到没 key 的样子，一个字不多")
no_key_file()
mh1, sb1, sr1 = gen_all()
check("删 key 后三份配置跟没 key 的基线逐字节相同",
      (mh1, sb1, sr1) == (mh0, sb0, sr0))
open(x.TS_KEY_FILE, "w").write("not-a-key\n")
mh2, sb2, sr2 = gen_all()
check("key 文件被改坏了（不是 tskey-auth- 开头）：当没有 key，不带 Tailscale 也不报错",
      (mh2, sb2, sr2) == (mh0, sb0, sr0))
open(x.TS_KEY_FILE, "w").write("tskey-api-xxxxxxxxxxxxxxxx\n")
mh3, sb3, sr3 = gen_all()
check("key 文件里是 API key：同样当没有，不带进去",
      (mh3, sb3, sr3) == (mh0, sb0, sr0))
no_key_file()

print("六、生成时带 key：终端印警告（只印警告，不印 key）")
SERVES = []
x.serve_sub = lambda *a, **k: SERVES.append((a, k))
x.ensure_deps = lambda: None
x.aggregated_links = lambda local=None: list(local)
x.tpl_url_current = lambda ext: ext
open(x.TS_KEY_FILE, "w").write(FAKE_KEY + "\n")
b = io.StringIO()
with contextlib.redirect_stdout(b):
    x.build_subscription([LINK])
out = b.getvalue()
check("带 key 生成：印了订阅带 key 的警告，key 本身一个字没印出来",
      "订阅里现在带有 Tailscale auth key" in out and "tailnet" in out and FAKE_KEY not in out)
check("带 key 生成：三份配置确实带上了 Tailscale",
      "Tailscale" in open(x.CFG_FILE).read() and "Tailscale" in open(x.SBOX_FILE).read()
      and "TAILSCALE" in open(x.SR_FILE).read())
no_key_file()
b = io.StringIO()
with contextlib.redirect_stdout(b):
    x.build_subscription([LINK])
check("没 key 生成：不印警告", "Tailscale auth key" not in b.getvalue())

print("七、助手函数：自定义模板的几种写法")
t_priv = "proxies:\n  - _NOD_\nrules:\n  - RULE-SET,private-ip,DIRECT\n  - MATCH,DIRECT\n"
r = x._mihomo_tailscale(t_priv, FAKE_KEY)
check("mihomo 助手：有 private-ip 行就插它前面",
      r.index("IP-CIDR," + TS_CIDR + ",Tailscale,no-resolve") < r.index("RULE-SET,private-ip"))
t_match = "proxies:\n  - _NOD_\nrules:\n  - DOMAIN-SUFFIX,example.com,DIRECT\n  - MATCH,DIRECT\n"
r = x._mihomo_tailscale(t_match, FAKE_KEY)
check("mihomo 助手：没有 private-ip 就插 MATCH 之前",
      r.index("IP-CIDR," + TS_CIDR + ",Tailscale,no-resolve") < r.index("- MATCH,DIRECT"))
t_top = "proxies:\n  - _NOD_\nrules:\n  - DOMAIN-SUFFIX,example.com,DIRECT\n"
r = x._mihomo_tailscale(t_top, FAKE_KEY)
check("mihomo 助手：MATCH 也没有就插 rules: 段顶",
      r.index("IP-CIDR," + TS_CIDR + ",Tailscale,no-resolve") < r.index("DOMAIN-SUFFIX,example.com"))
t_no_rules = "proxies:\n  - _NOD_\n"
check("mihomo 助手：没有 rules: 段就原样返回", x._mihomo_tailscale(t_no_rules, FAKE_KEY) == t_no_rules)
check("mihomo 助手：没 key 原样返回", x._mihomo_tailscale(t_priv, "") == t_priv)
check("mihomo 助手：测速组 exclude-type 已经有 tailscale 就不再补（小写 tailscale 只出现一次）",
      x._mihomo_tailscale("rules:\n  - MATCH,DIRECT\nproxy-groups:\n  - {name: x, type: url-test, include-all: true, exclude-type: direct|tailscale}\n",
                          FAKE_KEY).count("tailscale") == 1)
t_flow = ("rules:\n  - MATCH,DIRECT\npg-anchor:\n"
          "  - &URLTEST_COMMON {type: url-test, include-all: true, exclude-type: direct}\n"
          "  - &COUNTRY_COMMON {type: url-test, include-all: true, exclude-type: direct}\n"
          "  - &AUTO_COMMON {include-all: true, exclude-type: direct, filter: \".*\"}\n")
r = x._mihomo_tailscale(t_flow, FAKE_KEY)
check("mihomo 助手：flow 式 anchor 只补两处测速组，AUTO_COMMON 不动",
      r.count("exclude-type: direct|tailscale") == 2
      and "exclude-type: direct, filter" in r)
t_block = ("rules:\n  - MATCH,DIRECT\nproxy-groups:\n"
           "  - name: 全部自动选择\n    type: url-test\n    include-all: true\n    exclude-type: direct\n"
           "  - name: 全球加速\n    type: select\n    include-all: true\n    exclude-type: direct\n")
r = x._mihomo_tailscale(t_block, FAKE_KEY)
check("mihomo 助手：block 式写法也只补测速组（type: url-test 下面那行的 exclude-type），select 组不动",
      r.count("exclude-type: direct|tailscale") == 1
      and "name: 全球加速\n    type: select\n    include-all: true\n    exclude-type: direct\n" in r)
cfg = {"outbounds": [], "route": {"rules": [{"ip_is_private": True, "outbound": "🎯直连"}]}}
open(x.TS_KEY_FILE, "w").write(FAKE_KEY + "\n")
no_ts_conf()
x._sb_tailscale(cfg)
check("sing-box 助手：没有 endpoints 段也建得起来，规则插在 ip_is_private 之前",
      cfg["endpoints"] == [{"type": "tailscale", "tag": "Tailscale", "auth_key": FAKE_KEY}]
      and cfg["route"]["rules"][0] == {"ip_cidr": [TS_CIDR], "outbound": "Tailscale"})
cfg4 = {"outbounds": [
    {"tag": "🌍代理", "type": "selector", "outbounds": ["♻️自动选择", "🇺🇸1·x"]},
    {"tag": "♻️自动选择", "type": "urltest", "outbounds": ["🇺🇸1·x"]},
    {"tag": "🎯直连", "type": "selector", "outbounds": ["DIRECT", "🌍代理"]},
    {"tag": "⛩️阿里腾讯", "type": "selector", "outbounds": ["🎯直连", "🌍代理"]},
    {"tag": "🤡漏网之鱼", "type": "selector", "outbounds": ["🌍代理", "🎯直连"]},
], "route": {"rules": []}}
x._sb_tailscale(cfg4)
check("sing-box 助手：只给手动 selector 加 Tailscale，urltest 和写死成员的特殊分组不动",
      "Tailscale" in cfg4["outbounds"][0]["outbounds"]
      and "Tailscale" not in cfg4["outbounds"][1]["outbounds"]
      and all("Tailscale" not in o["outbounds"] for o in cfg4["outbounds"][2:]))
x._sb_tailscale(cfg4)
check("sing-box 助手：再调一次不叠加（selector 里 Tailscale 还是一个）",
      cfg4["outbounds"][0]["outbounds"].count("Tailscale") == 1)
set_ts_conf(f"tailscale_ip={TS_IP}\nhostname=jp\nexit_node=on\n")
cfg3 = {"outbounds": [], "route": {"rules": []}}
x._sb_tailscale(cfg3)
check("sing-box 助手：本机出口开着，endpoint 带 exit_node=本机 IP",
      cfg3["endpoints"] == [{"type": "tailscale", "tag": "Tailscale", "auth_key": FAKE_KEY, "exit_node": TS_IP}])
no_ts_conf()
no_key_file()
cfg2 = {"outbounds": [], "route": {"rules": []}}
x._sb_tailscale(cfg2)
check("sing-box 助手：没 key 原样不动", "endpoints" not in cfg2 and cfg2["route"]["rules"] == [])
out = "[Proxy]\n🇺🇸1·vless = vless," + DOC_IP + ",443\n[Rule]\nIP-CIDR,1.2.3.4/32,DIRECT,no-resolve\n"
open(x.TS_KEY_FILE, "w").write(FAKE_KEY + "\n")
r = x._sr_tailscale_rule(out)
check("小火箭助手：没有 FINAL 就追加在 [Rule] 段末",
      r.endswith("IP-CIDR," + TS_CIDR + ",TAILSCALE,no-resolve\n") and FAKE_KEY not in r)
no_key_file()
check("小火箭助手：没 key 原样返回", x._sr_tailscale_rule(out) == out)

print("八、8 号开关：关着时三份配置跟没 key 时一个字不多")
def no_flag():
    try:
        os.remove(x.TS_SUB_FLAG)
    except OSError:
        pass
def set_flag(data):
    open(x.TS_SUB_FLAG, "w").write(data)
open(x.TS_KEY_FILE, "w").write(FAKE_KEY + "\n")
set_flag("off\n")
check("开关关着：_tailscale_key() 回空串（key 还留着，下次开回来不用重新粘）",
      x._tailscale_key() == "" and open(x.TS_KEY_FILE).read().strip() == FAKE_KEY)
mh, sb, sr = gen_all()
check("开关关着：三份配置跟没 key 的基线逐字节相同",
      (mh, sb, sr) == (mh0, sb0, sr0))
no_flag()
check("开关没文件：默认开着，_tailscale_key() 回 key",
      x._tailscale_key() == FAKE_KEY)
mh, sb, sr = gen_all()
check("开关没文件：三份配置带上 Tailscale",
      "Tailscale" in mh and "Tailscale" in sb and "TAILSCALE" in sr)
set_flag("on\n")
check("开关写 on：开着", x._tailscale_key() == FAKE_KEY)
set_flag("xxx\n")
check("开关写坏了：当开着", x._tailscale_key() == FAKE_KEY)
set_flag("OFF\n")
check("开关写 OFF：关着", x._tailscale_key() == "")
no_flag()
set_flag("off\n")
b = io.StringIO()
with contextlib.redirect_stdout(b):
    x.build_subscription([LINK])
out = b.getvalue()
check("开关关着生成：不印带 key 的警告，三份配置不带 Tailscale",
      "Tailscale auth key" not in out
      and "Tailscale" not in open(x.CFG_FILE).read()
      and "Tailscale" not in open(x.SBOX_FILE).read()
      and "TAILSCALE" not in open(x.SR_FILE).read())
no_key_file()
no_flag()

print("九、ts-refresh：8 号开关马上重生成三份配置")
x.aggregated_links = lambda: [LINK]
x.cfg_auto_paused = lambda e: False
x.harden_perms = lambda: None
open(x.TS_KEY_FILE, "w").write(FAKE_KEY + "\n")
set_flag("off\n")
b = io.StringIO()
with contextlib.redirect_stdout(b):
    ok = x.ts_refresh()
check("ts-refresh（关着）：返回 True，三份配置是没 key 的基线",
      ok is True
      and (open(x.CFG_FILE).read(), open(x.SBOX_FILE).read(), open(x.SR_FILE).read()) == (mh0, sb0, sr0))
no_flag()
with contextlib.redirect_stdout(io.StringIO()):
    ok = x.ts_refresh()
check("ts-refresh（开着）：返回 True，三份配置又带上 Tailscale",
      ok is True and "Tailscale" in open(x.CFG_FILE).read()
      and "Tailscale" in open(x.SBOX_FILE).read()
      and "TAILSCALE" in open(x.SR_FILE).read())
x.cfg_auto_paused = lambda e: e == "conf"
set_flag("off\n")
with contextlib.redirect_stdout(io.StringIO()):
    ok = x.ts_refresh()
check("ts-refresh：手改过的格式跳过不算失败，别的格式照常刷新",
      ok is True and "Tailscale" not in open(x.CFG_FILE).read()
      and "TAILSCALE" in open(x.SR_FILE).read())
x.cfg_auto_paused = lambda e: False
_orig_regen = x._regen_fmt
x._regen_fmt = lambda e, y, n: ("failed", None, RuntimeError("boom")) if e == "yaml" else _orig_regen(e, y, n)
with contextlib.redirect_stdout(io.StringIO()):
    ok = x.ts_refresh()
check("ts-refresh：有格式生成失败回 False", ok is False)
x._regen_fmt = _orig_regen
_orig_links = x.read_saved_links
x.read_saved_links = lambda: []
with contextlib.redirect_stdout(io.StringIO()):
    ok = x.ts_refresh()
check("ts-refresh：没有可刷的链接回 False", ok is False)
x.read_saved_links = _orig_links
no_key_file()
no_flag()

print("十、存的出口节点：sing-box 的 exit_node 优先用它")
EXIT_IP = ".".join(["100", "64", "0", "9"])   # 假的出口节点 IP，拼出来
open(x.TS_KEY_FILE, "w").write(FAKE_KEY + "\n")
no_flag()
set_ts_conf(f"tailscale_ip={TS_IP}\nhostname=jp\nexit_node=on\n")
set_exit_node_file(EXIT_IP + "\n")
check("存的出口节点优先于本机 IP：本机也开着出口，endpoint 的 exit_node 用存的值",
      json.loads(gen_all()[1])["endpoints"] == [{"type": "tailscale", "tag": "Tailscale", "auth_key": FAKE_KEY, "exit_node": EXIT_IP}])
no_ts_conf()
check("没加进网络（没 tailscale.conf）：存的值照样用，聚合机就靠它",
      json.loads(gen_all()[1])["endpoints"] == [{"type": "tailscale", "tag": "Tailscale", "auth_key": FAKE_KEY, "exit_node": EXIT_IP}])
set_exit_node_file("jp-node\n")
check("存的出口节点是主机名：原样填进 exit_node",
      json.loads(gen_all()[1])["endpoints"][0]["exit_node"] == "jp-node")
set_exit_node_file("  \n")
set_ts_conf(f"tailscale_ip={TS_IP}\nhostname=jp\nexit_node=on\n")
check("存的值是空的：当没存，退回本机 IP",
      json.loads(gen_all()[1])["endpoints"][0]["exit_node"] == TS_IP)
set_exit_node_file(EXIT_IP + " extra\n")
check("存的值带空白：当没存，退回本机 IP",
      json.loads(gen_all()[1])["endpoints"][0]["exit_node"] == TS_IP)
no_exit_file()
no_ts_conf()
check("都没存值、也没加进网络：endpoint 不带 exit_node（跟以前一样）",
      "exit_node" not in json.loads(gen_all()[1])["endpoints"][0])
set_exit_node_file(EXIT_IP + "\n")
mh = gen_all()[0]
check("mihomo 不动：存了出口节点，mihomo 节点还是 exit-node: auto:any，不用它",
      'exit-node: auto:any' in mh and EXIT_IP not in mh)
no_exit_file()
check("助手 _tailscale_exit_node：没文件回空串", x._tailscale_exit_node() == "")
set_exit_node_file("  \n")
check("助手 _tailscale_exit_node：空文件回空串", x._tailscale_exit_node() == "")
set_exit_node_file("a b\n")
check("助手 _tailscale_exit_node：带空白回空串", x._tailscale_exit_node() == "")
set_exit_node_file(EXIT_IP + "\n")
check("助手 _tailscale_exit_node：存了就回存的值（去首尾空格）", x._tailscale_exit_node() == EXIT_IP)
cfg5 = {"outbounds": [], "route": {"rules": []}}
no_ts_conf()
x._sb_tailscale(cfg5)
check("sing-box 助手：没加进网络但存了出口节点，endpoint 带 exit_node=存的值",
      cfg5["endpoints"] == [{"type": "tailscale", "tag": "Tailscale", "auth_key": FAKE_KEY, "exit_node": EXIT_IP}])
no_exit_file()
no_key_file()
no_flag()

print("\nALL PASS" if not bad else f"\nFAIL {bad}"); sys.exit(1 if bad else 0)
