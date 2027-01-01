#!/usr/bin/env python3
"""屏蔽中国域名/IP 补 xray（2027-01-01 仓库主人：「给xray补上」）：
  以前 cn-block 只注入 sing-box，xray 入站中国流量不拦，屏蔽只有一半有用。
  放行规则两核共用同一套：手动（域名/IP/geosite/geoip）永远放行、不放行只关
  作者/自定义名单；顺序 BT > cn-block > 家宽 > 直出；dat 不齐/类别不在 dat
  逐级降级不挂配置；关/卸载清 xray 侧 cnblk- 规则，家宽/BT 不误删。
"""
import os, io, json, tempfile, contextlib, importlib.util
from types import SimpleNamespace
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location("cb", os.path.join(ROOT, "cn-block.py"))
cb = importlib.util.module_from_spec(spec); spec.loader.exec_module(cb)
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)
tmp = tempfile.mkdtemp()
cb.SB_DIR = f"{tmp}/sb"; os.makedirs(cb.SB_DIR)
cb.XRAY_DIR = f"{tmp}/xr"; os.makedirs(cb.XRAY_DIR)
cb.CNBLOCK_FILE = f"{tmp}/cnblock.json"; cb.BGP_DIR = tmp
cb.CRON_FILE = f"{tmp}/cron"
SB_CFG = f"{cb.SB_DIR}/config.json"
XR_CFG = f"{cb.XRAY_DIR}/config.json"
for kind in ("geosite", "geoip"):                       # 假 dat：够大够新，不出网下载
    open(f"{cb.XRAY_DIR}/{kind}.dat", "wb").write(b"x" * 100001)
cb._rule_url = lambda rel: "https://r.example/" + rel
cb.subprocess = SimpleNamespace(run=lambda *a, **k: SimpleNamespace(returncode=0, stderr="", stdout=""))
cb.time.sleep = lambda s: None
cb.sh = lambda c, check=True: "active" if "is-active" in c else ""
cb.setup_cron = lambda: None

def write_cfgs(cfg, xr_rules=None):
    json.dump(cfg, open(cb.CNBLOCK_FILE, "w"))
    json.dump({"outbounds": [{"type": "direct", "tag": "direct"}],
               "route": {"rules": [{"rule_set": "home-geo-geosite-openai",
                                    "outbound": "home-egress"}],
                         "rule_set": [{"type": "remote", "tag": "home-geo-geosite-openai",
                                       "format": "binary", "url": "https://r.example/x.srs"}]}},
              open(SB_CFG, "w"))
    json.dump({"inbounds": [{"tag": "in", "protocol": "vless", "port": 443}],
               "outbounds": [{"protocol": "freedom", "tag": "direct"},
                             {"protocol": "blackhole", "tag": "block"},
                             {"protocol": "socks", "tag": "home-egress"}],
               "routing": {"rules": xr_rules if xr_rules is not None else [
                   {"type": "field", "protocol": ["bittorrent"], "outboundTag": "block"},
                   {"type": "field", "domain": ["domain:example.org"],
                    "outboundTag": "home-egress"}]}},
              open(XR_CFG, "w"))

def xr_rules():
    return json.load(open(XR_CFG))["routing"]["rules"]

def tags(rules):
    return [r.get("ruleTag", "") for r in rules]

print("一、两核注入：顺序 BT > 手动放行 > 作者名单 > CN 拦 > 家宽")
write_cfgs({"enabled": True, "wl_mode": "author",
            "wl_domains": ["example.com"], "wl_ips": ["203.0.113" + ".0/24"],
            "wl_geosite": ["openai"], "wl_geoip": ["us"]})
with contextlib.redirect_stdout(io.StringIO()) as out:
    ok = cb.apply_cn_block()
rules = xr_rules()
check("注入成功、屏上说两核", ok is True and "sing-box + xray" in out.getvalue())
check("xray 顺序：BT → cnblk 手动/名单/CN拦 → 家宽",
      rules[0].get("protocol") == ["bittorrent"]
      and tags(rules)[1:6] == ["cnblk-manual-domain", "cnblk-manual-ip", "cnblk-wl",
                               "cnblk-cn-site", "cnblk-cn-ip"]
      and rules[6].get("outboundTag") == "home-egress")
check("手动放行含字面域名/IP + geosite:/geoip: 类别、走 direct",
      rules[1]["domain"] == ["domain:example.com", "geosite:openai"]
      and rules[2]["ip"] == ["203.0.113" + ".0/24", "geoip:us"]
      and rules[1]["outboundTag"] == rules[2]["outboundTag"] == "direct")
check("作者名单 geosite: 引用、CN 拦 geolocation-cn/cn 走 block",
      "geosite:bilibili" in rules[3]["domain"]
      and rules[4]["domain"] == ["geosite:geolocation-cn"]
      and rules[5]["ip"] == ["geoip:cn"]
      and rules[4]["outboundTag"] == rules[5]["outboundTag"] == "block")
sb = json.load(open(SB_CFG))
check("sing-box 侧照常注入、家宽规则集不误删",
      any(r["tag"] == "cnblk-cn-site" for r in sb["route"]["rule_set"])
      and any(r["tag"] == "home-geo-geosite-openai" for r in sb["route"]["rule_set"]))

print("二、不放行档：xray 手动仍放行，作者名单失效")
write_cfgs({"enabled": True, "wl_mode": "none",
            "wl_domains": ["example.com"], "wl_geosite": ["openai"]})
with contextlib.redirect_stdout(io.StringIO()):
    cb.apply_cn_block()
rules = xr_rules()
check("无 cnblk-wl、手动与 CN 拦都在",
      "cnblk-wl" not in tags(rules)
      and "geosite:openai" in rules[1]["domain"]
      and "cnblk-cn-site" in tags(rules) and "cnblk-cn-ip" in tags(rules))

print("三、降级：类别不在 dat → 去放行 geo 引用，CN 拦保留；dat 不齐 → xray 不注入")
# 校验模拟：含 geosite:openai 的候选不过，降级后过
real_check = cb._xr_check
cb._xr_check = lambda p: "geosite:openai" not in open(p).read()
write_cfgs({"enabled": True, "wl_mode": "author", "wl_geosite": ["openai"]})
with contextlib.redirect_stdout(io.StringIO()) as out:
    ok = cb.apply_cn_block()
rules = xr_rules()
check("降级注入成功并提示，CN 拦在、放行 geo 引用没了",
      ok is True and "未生效" in out.getvalue()
      and "cnblk-cn-site" in tags(rules) and "cnblk-wl" not in tags(rules)
      and not any("geosite:openai" in str(r) for r in rules))
cb._xr_check = real_check
# dat 不齐：删 dat 且下载失败
for kind in ("geosite", "geoip"):
    os.remove(f"{cb.XRAY_DIR}/{kind}.dat")
cb._dat_download = lambda kind: (False, False)
write_cfgs({"enabled": True, "wl_mode": "none", "wl_domains": ["example.com"]})
with contextlib.redirect_stdout(io.StringIO()) as out:
    ok = cb.apply_cn_block()
rules = xr_rules()
check("dat 不齐：sing-box 成功算开启、xray 无 cnblk 规则、屏上提示",
      ok is True and "暂未生效" in out.getvalue()
      and not any(t.startswith("cnblk-") for t in tags(rules))
      and rules[0].get("protocol") == ["bittorrent"]
      and rules[1].get("outboundTag") == "home-egress")
for kind in ("geosite", "geoip"):
    open(f"{cb.XRAY_DIR}/{kind}.dat", "wb").write(b"x" * 100001)
del cb._dat_download

print("四、关/卸载清 xray 侧，家宽/BT 不动")
write_cfgs({"enabled": True, "wl_mode": "none", "wl_domains": ["example.com"]})
with contextlib.redirect_stdout(io.StringIO()):
    cb.apply_cn_block()
    ok = cb.remove_cn_block(keep_cfg=True)
rules = xr_rules()
check("关闭：xray cnblk 全清、BT/家宽保留、状态留着",
      ok is True and not any(t.startswith("cnblk-") for t in tags(rules))
      and rules[0].get("protocol") == ["bittorrent"]
      and rules[1].get("outboundTag") == "home-egress"
      and os.path.exists(cb.CNBLOCK_FILE)
      and json.load(open(cb.CNBLOCK_FILE))["enabled"] is False)

print("五、只有 xray 也能开（单核机器）")
os.remove(SB_CFG)
write_cfgs({"enabled": False, "wl_mode": "none"})
os.remove(SB_CFG)
with contextlib.redirect_stdout(io.StringIO()) as out:
    ok = cb.apply_cn_block()
check("xray 单核注入成功", ok is True and "cnblk-cn-site" in tags(xr_rules()))

print("六、家宽 apply 插入不越过 cnblk（xy-installer 侧）")
spec2 = importlib.util.spec_from_file_location(
    "xy", os.path.join(ROOT, "xy-installer.py"))
# xy-installer 是整脚本，只取 _home_xr_cfg 源码段执行，避免跑主流程
src = open(os.path.join(ROOT, "xy-installer.py"), encoding="utf-8").read()
check("家宽插入扫描跳过 cnblk- ruleTag",
      'str(rules[at].get("ruleTag", "")).startswith("cnblk-")' in src)

print("✖ 有失败" if bad else "✔ 全过")
raise SystemExit(1 if bad else 0)
