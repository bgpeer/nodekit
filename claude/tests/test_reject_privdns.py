#!/usr/bin/env python3
"""mihomo nameserver-policy 的 rule-set:reject 行：开了私人 DNS 就把私人 DoH 插入、
公共 AdGuard 保留（仓库主人 12/26「公共的保留私人的也插入了」「两个都写」）。
mihomo 列表内并发竞速、谁先答用谁，私人挂了公共兜底。没开私人 DNS 时生成逐字节不变；
自定义模板没有这一行就静默原样。"""
import os, sys, tempfile, importlib.util
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)

def load(name, path):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, path))
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    return mod

x = load("xy", "xy-installer.py")
x.BGP_DIR = tempfile.mkdtemp()

PUB = "https" + "://dns." + "adguard" + ".com/dns-query"
DOH1 = "https" + "://dns1." + "example" + ".com:10443/dns-query/abc123"
DOH2 = "https" + "://dns2." + "example" + ".com:10443/dns-query/def456"
TPL = ('dns:\n  proxy-server-nameserver: ["https" + "://doh." + "example" + "/dns-query"]\n'
       '  nameserver-policy:\n'
       '    "rule-set:private": ["system"]\n'
       f'    "rule-set:reject": ["{PUB}"]\n'
       '    "rule-set:cn": ["https" + "://doh." + "pub" + "/dns-query"]\n')

def nodes(*pairs):
    return [("n", {"server": name, "_privdns": doh}) for name, doh in pairs]

# ① 开私人 DNS：私人 + 公共两个都写，其他行不动
r = x._mihomo_privdns(TPL, nodes(("a.example.com", DOH1)))
check("reject 行含私人 DoH + 公共 AdGuard",
      f'"rule-set:reject": ["{DOH1}", "{PUB}"]' in r)
check("nameserver-policy 其他行不动",
      '"rule-set:private": ["system"]' in r and '"rule-set:cn": ["https" + "://doh." + "pub" + "/dns-query"]' in r)
check("proxy-server-nameserver-policy 照常插入", '"a.example.com": ["%s"]' % DOH1 in r)

# ② 没开私人 DNS：逐字节一致
check("没开私人 DNS 生成逐字节不变", x._mihomo_privdns(TPL, []) == TPL)
check("节点没用私有名也逐字节不变",
      x._mihomo_privdns(TPL, [("n", {"server": "a.example.com"})]) == TPL)

# ③ 聚合两个不同私人 DNS：三个都在、去重排序；同地址两台只写一次
r = x._mihomo_privdns(TPL, nodes(("b.example.com", DOH2), ("a.example.com", DOH1),
                                 ("c.example.com", DOH1)))
check("聚合两个私人 DNS + 公共，排序稳定不重复",
      f'"rule-set:reject": ["{DOH1}", "{DOH2}", "{PUB}"]' in r)

# ④ 自定义模板无 reject 行 / 多行写法：原样、不报错
t_no = 'dns:\n  nameserver-policy:\n    "+.cn": ["c"]\n'
r = x._mihomo_privdns(t_no, nodes(("a.example.com", DOH1)))
check("无 reject 行不硬塞", "rule-set:reject" not in r and '"+.cn": ["c"]' in r)
t_multi = ('dns:\n  nameserver-policy:\n    "rule-set:reject":\n'
           f'      - "{PUB}"\n')
r = x._mihomo_privdns(t_multi, nodes(("a.example.com", DOH1)))
check("多行列表写法原样保留", f'      - "{PUB}"' in r and DOH1 not in r.split("rule-set:reject")[1])

# ⑤ 模板里已含私人地址不重复插入
t_has = TPL.replace(f'["{PUB}"]', f'["{DOH1}", "{PUB}"]')
r = x._mihomo_privdns(t_has, nodes(("a.example.com", DOH1)))
check("已含私人地址不重复", r.count(f'"rule-set:reject": ["{DOH1}", "{PUB}"]') == 1)

print("全部通过" if not bad else f"{bad} 项失败")
sys.exit(1 if bad else 0)
