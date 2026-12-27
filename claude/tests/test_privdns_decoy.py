#!/usr/bin/env python3
"""私有名普通流量（浏览器打开 naive 隐藏子域名看伪装站，真机 2026-12-27）：
naive-tcp 通、伪装站 ERR_CONNECTION_RESET。本地 caddy 实测 GET h1/h2 都正常，
断在客户端：proxy-server-nameserver-policy / domain_resolver 只管拨号到节点
服务器，浏览器请求走 nameserver-policy + rules——私有名公网无记录，
「+.根域名 → 国内 DoH」查无此名、gfw/geolocation 规则又排在直连后缀前面。
修：mihomo nameserver-policy 精确条目 + rules 首条 DOMAIN,私有名,DIRECT；
sing-box dns 规则插最前 + route 规则判直连（sniff/hijack-dns 之后）。"""
import os, importlib.util
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)

spec = importlib.util.spec_from_file_location("xy", os.path.join(ROOT, "xy-installer.py"))
x = importlib.util.module_from_spec(spec); spec.loader.exec_module(x)

try:
    import yaml
except ImportError:
    yaml = None

NAME = "naive.abc123.example"
DOH = "https://dns.example/dns-query"
nodes = [("naive", {"server": NAME, "_privdns": DOH})]

# ── mihomo：作者模板形态（proxy-server-nameserver + nameserver-policy 有 +.根域名 + rules）──
tpl = ("dns:\n"
       "  proxy-server-nameserver: [https://doh.example/dns-query]\n"
       "  nameserver-policy:\n"
       "    \"+.example\": [https://cn.example/dns-query]\n"
       "    \"rule-set:gfw\": [https://global.example/dns-query]\n"
       "rules:\n"
       "  - RULE-SET,gfw,PROXY\n"
       "  - DOMAIN-SUFFIX,example,DIRECT\n"
       "  - MATCH,PROXY\n")
r = x._mihomo_privdns(tpl, nodes)
if yaml:
    d = yaml.safe_load(r)
    check("mihomo 节点拨号 policy 照旧", d["dns"]["proxy-server-nameserver-policy"] == {NAME: [DOH]})
    check("mihomo nameserver-policy 精确条目指私有 DNS、+.根域名留着",
          d["dns"]["nameserver-policy"].get(NAME) == [DOH]
          and d["dns"]["nameserver-policy"].get("+.example") == ["https://cn.example/dns-query"])
    check("mihomo rules 首条私有名直连、原规则顺序不变",
          d["rules"][0] == f"DOMAIN,{NAME},DIRECT"
          and d["rules"][1:] == ["RULE-SET,gfw,PROXY", "DOMAIN-SUFFIX,example,DIRECT", "MATCH,PROXY"])
r2 = x._mihomo_privdns(r, nodes)
check("mihomo 重跑不重复加", r2.count(f"DOMAIN,{NAME},DIRECT") == 1
      and (yaml is None or yaml.safe_load(r2)["dns"]["nameserver-policy"].get(NAME) == [DOH]))

# ── mihomo 兜底路（没 proxy-server-nameserver，写进 nameserver-policy）：不重复条目 ──
t3 = "dns:\n  nameserver-policy:\n    \"+.cn\": [c]\nrules:\n  - MATCH,PROXY\n"
r3 = x._mihomo_privdns(t3, nodes)
check("mihomo 兜底路 nameserver-policy 只一份、rules 首条直连",
      r3.count(f'"{NAME}":') == 1 and f"- DOMAIN,{NAME},DIRECT" in r3)

# ── 没私有名：一个字不动 ──
check("无私有名原样返回", x._mihomo_privdns(tpl, []) == tpl)

# ── sing-box：dns 规则最前、route 规则在动作规则后判直连 ──
cfg = {
    "dns": {"servers": [{"tag": "bootstrap", "type": "udp", "server": "1.2.3.4"},
                        {"tag": "local", "type": "https", "server": "dns.example"}],
            "rules": [{"rule_set": ["reject"], "action": "reject"},
                      {"rule_set": ["cn"], "server": "local"}],
            "final": "local"},
    "outbounds": [{"type": "selector", "tag": "🎯直连", "outbounds": ["direct"]},
                  {"type": "direct", "tag": "direct"},
                  {"type": "naive", "tag": "naive-tcp", "server": NAME}],
    "route": {"rules": [{"action": "sniff"},
                        {"action": "hijack-dns", "protocol": "dns"},
                        {"rule_set": ["gfw"], "outbound": "PROXY"}],
              "default_domain_resolver": "bootstrap"},
}
x._sb_privdns(cfg, nodes)
check("sing-box 出站 domain_resolver 照旧",
      cfg["outbounds"][2].get("domain_resolver") == {"server": "privdns"})
check("sing-box dns 规则插最前指私有 DNS",
      cfg["dns"]["rules"][0] == {"domain": [NAME], "server": "privdns"}
      and cfg["dns"]["rules"][1] == {"rule_set": ["reject"], "action": "reject"})
check("sing-box route 私有名直连在 sniff/hijack 后、分流前",
      cfg["route"]["rules"][2] == {"domain": [NAME], "outbound": "🎯直连"}
      and cfg["route"]["rules"][3] == {"rule_set": ["gfw"], "outbound": "PROXY"})
x._sb_privdns(cfg, nodes)
check("sing-box 重跑不重复加规则",
      sum(1 for r in cfg["dns"]["rules"] if r.get("domain") == [NAME]) == 1
      and sum(1 for r in cfg["route"]["rules"] if r.get("domain") == [NAME]) == 1)

print("FAIL" if bad else "OK", bad)
raise SystemExit(1 if bad else 0)
