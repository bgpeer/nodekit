#!/usr/bin/env python3
"""屏蔽中国域名 · 手动放行规则三类（2027-01-01 仓库主人规格，同家宽分流）：
  菜单 4 分 1 域名/IP｜2 geosite｜3 geoip｜4 删除已添加规则（分类逐个删）｜0 返回。
  手动规则优先级最高、永远生效；「不放行」只关作者名单与自定义名单链接。
  类别校验写错忽略（claude 别名 anthropic）；存量单条域名/IP、自定义链接不丢。
"""
import os, io, sys, json, tempfile, contextlib, importlib.util
from types import SimpleNamespace
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location("cb", os.path.join(ROOT, "cn-block.py"))
cb = importlib.util.module_from_spec(spec); spec.loader.exec_module(cb)
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)
tmp = tempfile.mkdtemp()
cb.SB_DIR = f"{tmp}/sb"; os.makedirs(cb.SB_DIR)
cb.CNBLOCK_FILE = f"{tmp}/cnblock.json"; cb.BGP_DIR = tmp
cb.CRON_FILE = f"{tmp}/cron"
SB_CFG = f"{cb.SB_DIR}/config.json"
cb._rule_url = lambda rel: "https://r.example/" + rel
cb.subprocess = SimpleNamespace(run=lambda *a, **k: SimpleNamespace(returncode=0, stderr="", stdout=""))
cb.time.sleep = lambda s: None
cb.sh = lambda c, check=True: "active" if "is-active" in c else ""
cb.setup_cron = lambda: None
# 类别校验不出网：openai/anthropic/us 存在，nope 不存在，flaky 校验不了
cb._geo_check = lambda kind, cat: {"openai": True, "anthropic": True, "us": True,
                                   "nope": False}.get(cat)

def write_cfg(cfg):
    json.dump(cfg, open(cb.CNBLOCK_FILE, "w"))
    json.dump({"outbounds": [{"type": "direct", "tag": "direct"}],
               "route": {"rules": [{"rule_set": "home-geo-geosite-openai", "outbound": "home-egress"}],
                         "rule_set": [{"type": "remote", "tag": "home-geo-geosite-openai",
                                       "format": "binary", "url": "https://r.example/x.srs"}]}},
              open(SB_CFG, "w"))

print("一、不放行档：手动规则仍放行，作者名单失效")
write_cfg({"enabled": True, "wl_mode": "none",
           "wl_domains": ["example.com"], "wl_ips": ["203.0.113" + ".0/24"],
           "wl_geosite": ["openai"], "wl_geoip": ["us"]})
with contextlib.redirect_stdout(io.StringIO()):
    ok = cb.apply_cn_block()
conf = json.load(open(SB_CFG))
tags = [r["tag"] for r in conf["route"]["rule_set"]]
check("注入成功", ok is True)
check("手动 geosite/geoip 规则集在（cnblk-manual- 前缀）",
      "cnblk-manual-geosite-openai" in tags and "cnblk-manual-geoip-us" in tags)
check("作者名单一组都没有（不放行只关名单）",
      not any(t.startswith("cnblk-wl-") and t != "cnblk-wl-custom" for t in tags))
check("家宽 home-geo- 规则集/规则没被误删",
      "home-geo-geosite-openai" in tags
      and any(r.get("rule_set") == "home-geo-geosite-openai" for r in conf["route"]["rules"]))
rules = conf["route"]["rules"]
first = rules[0]
check("手动放行排第一、走 direct、在 CN 拦截之前",
      first.get("outbound") == "direct"
      and "cnblk-manual-geosite-openai" in first["rule_set"]
      and "cnblk-wl-custom" in first["rule_set"]
      and rules.index(first) < next(i for i, r in enumerate(rules)
                                     if r.get("rule_set") == "cnblk-cn-site"))
check("手动 geo 远程 srs 24h 自动更新",
      all(r.get("update_interval") == "24h" for r in conf["route"]["rule_set"]
          if r["tag"].startswith("cnblk-manual-")))

print("二、作者名单档：手动在名单之前")
write_cfg({"enabled": True, "wl_mode": "author", "wl_geosite": ["openai"]})
with contextlib.redirect_stdout(io.StringIO()):
    cb.apply_cn_block()
rules = json.load(open(SB_CFG))["route"]["rules"]
check("顺序：手动 → 作者名单 → CN 拦",
      "cnblk-manual-geosite-openai" in rules[0]["rule_set"]
      and any(str(x).startswith("cnblk-wl-") for x in rules[1]["rule_set"])
      and rules[2].get("rule_set") == "cnblk-cn-site")

print("三、菜单三类添加/批量/写错忽略/分类删除")
write_cfg({"enabled": False, "wl_mode": "none",
           "wl_domains": ["old.example"], "wl_url": "https://r.example/wl.py"})
ANS = []
cb._ask = lambda p="": ANS.pop(0) if ANS else "0"
def run_menu(*a):
    ANS[:] = list(a)
    b = io.StringIO()
    with contextlib.redirect_stdout(b):
        cb.custom_allow_menu()
    return b.getvalue()
out = run_menu("0")
check("菜单布局：1 域名/IP 2 geosite 3 geoip 4 删除已添加规则 0 返回",
      all(s in out for s in ("1. 域名/IP", "2. geosite", "3. geoip",
                             "4. 删除已添加规则", "0. 返回")))
check("存量单条域名还在列表里", "old.example" in out)
out = run_menu("1", "a.example,203.0.113" + ".1，bad..x", "0")
cfg = json.load(open(cb.CNBLOCK_FILE))
check("域名/IP 逗号批量添加、不合法跳过",
      "a.example" in cfg["wl_domains"] and "203.0.113" + ".1/32" in cfg["wl_ips"]
      and "跳过" in out)
out = run_menu("2", "openai,claude,nope,flaky", "0")
cfg = json.load(open(cb.CNBLOCK_FILE))
check("geosite 批量：openai 加、claude 别名 anthropic、写错/校验不了忽略并提示",
      cfg["wl_geosite"] == ["openai", "anthropic"] and out.count("忽略") == 2
      and "claude 对应 anthropic" in out)
out = run_menu("3", "us", "0")
cfg = json.load(open(cb.CNBLOCK_FILE))
check("geoip 添加", cfg["wl_geoip"] == ["us"])
check("自定义链接存量不丢", cfg.get("wl_url") == "https://r.example/wl.py")
out = run_menu("4", "0", "0")
check("删除子菜单：1 域名/IP 2 geosite 3 geoip 0 返回",
      all(s in out for s in ("1. 域名/IP", "2. geosite", "3. geoip", "0. 返回")))
run_menu("4", "2", "1", "0", "0")          # 删 geosite 第 1 条（openai）
cfg = json.load(open(cb.CNBLOCK_FILE))
check("分类逐个删：只删 geosite 那条，geoip/域名不动",
      cfg["wl_geosite"] == ["anthropic"] and cfg["wl_geoip"] == ["us"]
      and "old.example" in cfg["wl_domains"])
run_menu("4", "1", "a", "0", "0")          # 域名/IP 全删
cfg = json.load(open(cb.CNBLOCK_FILE))
check("域名/IP 类 a=全部删，geo 不动",
      cfg["wl_domains"] == [] and cfg["wl_ips"] == [] and cfg["wl_geoip"] == ["us"])

print("四、指纹含手动 geo（凌晨刷新比对）")
s1 = cb._wl_sig({"wl_mode": "none", "wl_geosite": ["openai"]})
s2 = cb._wl_sig({"wl_mode": "none", "wl_geosite": ["anthropic"]})
check("手动类别变了指纹就变", s1 != s2)

print("\nALL PASS" if not bad else f"\nFAIL {bad}"); sys.exit(1 if bad else 0)
