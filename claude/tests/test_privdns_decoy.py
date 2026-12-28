#!/usr/bin/env python3
"""私有名只许解析节点，不许普通流量解析（仓库主人 2026-12-28：「假域名本来就
不允许被解析的，只允许他解析节点」）。

#1258 曾给浏览器补过通路（mihomo nameserver-policy 精确条目 + rules 首条
DOMAIN,私有名,DIRECT；sing-box dns 规则 + route 直连规则），让浏览器能打开
naive 隐藏子域名的伪装站。已撤掉：拨号通路（proxy-server-nameserver-policy /
domain_resolver）照旧，浏览器 / App 打开隐藏域名解析不到、打不开是设计如此。
兜底路（没 proxy-server-nameserver 时写进 nameserver-policy）是拨号用的，保留。"""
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
    check("mihomo nameserver-policy 没有私有名浏览器条目、+.根域名留着",
          NAME not in d["dns"]["nameserver-policy"]
          and d["dns"]["nameserver-policy"].get("+.example") == ["https://cn.example/dns-query"])
    check("mihomo rules 没有私有名直连、原规则原样",
          d["rules"] == ["RULE-SET,gfw,PROXY", "DOMAIN-SUFFIX,example,DIRECT", "MATCH,PROXY"])
check("mihomo 产物里没有 DOMAIN,私有名,DIRECT", f"DOMAIN,{NAME},DIRECT" not in r)
r2 = x._mihomo_privdns(r, nodes)
check("mihomo 重跑不加浏览器条目", f"DOMAIN,{NAME},DIRECT" not in r2
      and (yaml is None or NAME not in yaml.safe_load(r2)["dns"]["nameserver-policy"]))

# ── mihomo 兜底路（没 proxy-server-nameserver，拨号条目写进 nameserver-policy）：保留，只一份 ──
t3 = "dns:\n  nameserver-policy:\n    \"+.cn\": [c]\nrules:\n  - MATCH,PROXY\n"
r3 = x._mihomo_privdns(t3, nodes)
check("mihomo 兜底路拨号条目只一份、无浏览器直连规则",
      r3.count(f'"{NAME}":') == 1 and f"DOMAIN,{NAME},DIRECT" not in r3)

# ── 没私有名：一个字不动 ──
check("无私有名原样返回", x._mihomo_privdns(tpl, []) == tpl)

# ── sing-box：拨号 domain_resolver 照旧，dns/route 规则一个字不动 ──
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
dns_rules0 = [dict(r) for r in cfg["dns"]["rules"]]
route_rules0 = [dict(r) for r in cfg["route"]["rules"]]
x._sb_privdns(cfg, nodes)
check("sing-box 出站 domain_resolver 照旧",
      cfg["outbounds"][2].get("domain_resolver") == {"server": "privdns"})
check("sing-box dns 规则没有私有名浏览器条目", cfg["dns"]["rules"] == dns_rules0)
check("sing-box route 规则没有私有名直连", cfg["route"]["rules"] == route_rules0)
x._sb_privdns(cfg, nodes)
check("sing-box 重跑仍不加浏览器规则",
      cfg["dns"]["rules"] == dns_rules0 and cfg["route"]["rules"] == route_rules0)

print("FAIL" if bad else "OK", bad)
raise SystemExit(1 if bad else 0)
