#!/usr/bin/env python3
"""家宽落地机（菜单 9，2026-12-28 批准）：SOCKS5 出口 + 家宽入站节点。
覆盖：开关关/开 × sing-box/xray 配置变换、UDP 关拒绝不直出、自定义名三格式、
凭据不进订阅/链接、删除清理、聚合只带节点链接、无落地机时配置逐字节不变、
粘贴链接解析、规则规范化/预设、本地 SOCKS5 服务端模拟（认证/出口/UDP/错密码）。
全部假值（example.com / 127.0.0.1），不绑特权端口、不调 systemctl/网络外联。"""
import importlib.util, io, json, os, socket, sys, tempfile, threading, contextlib

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
TMP = tempfile.mkdtemp(prefix="home-egress-")
os.environ["BGP_DIR"] = TMP
spec = importlib.util.spec_from_file_location("xy", os.path.join(ROOT, "xy-installer.py"))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)

fails = []
def chk(cond, name):
    print(("  ✔ " if cond else "  ✖ ") + name)
    if not cond:
        fails.append(name)

m.BGP_DIR = TMP
m.HOME_STATE = os.path.join(TMP, "home-egress.json")
m.BT_STATE = os.path.join(TMP, "bt.json")
m.SB_DIR = os.path.join(TMP, "sing-box"); os.makedirs(m.SB_DIR, exist_ok=True)
m.XRAY_DIR = os.path.join(TMP, "xray"); os.makedirs(m.XRAY_DIR, exist_ok=True)
m.NODE_FILE = os.path.join(TMP, "xy-nodes.txt")
m.LINKS_FILE = os.path.join(TMP, "nodes.links")
m.STATE_FILE = os.path.join(TMP, "state.json")
json.dump({"host": "example.com", "prefix": "🇺🇸USA", "sb": ["hy2"], "xray": ["trojan"]},
          open(m.STATE_FILE, "w"))
m.G.update({"host": "example.com", "prefix": "🇺🇸USA"})
m.core_check = lambda binp, path: (True, "")
m.fw_sync = lambda: None
m.netprofile_sync = lambda: None
m.subprocess.Popen = lambda *a, **k: None
sub_calls = []
m.build_subscription = lambda links, new_token=False: sub_calls.append(list(links))

def landing(**kw):
    d = {"id": "1", "server": "home.example", "port": 1080, "username": "u1",
         "password": "s3cret-pw", "name": "家宽", "udp": False, "in_sub": True,
         "core": "sb", "in_port": 23456,
         "in_password": "AAAAAAAAAAAAAAAAAAAAAA==",
         "method": "2022-blake3-aes-128-gcm", "link": ""}
    d.update(kw)
    return d

def st(**kw):
    """单落地状态；kw 里 split/rules/presets/split_target 是全局字段，其余进落地。"""
    g = {k: kw.pop(k) for k in ("split", "rules", "presets", "split_target") if k in kw}
    d = {"landings": [landing(**kw)], "split": False, "rules": ["netflix.com"],
         "presets": [], "split_target": "1"}
    d.update(g)
    return d

SB0 = {"inbounds": [{"type": "hysteria2", "tag": "🇺🇸USA·hy2", "listen": "::", "listen_port": 443}],
       "outbounds": [{"type": "direct", "tag": "direct"}]}
XR0 = {"inbounds": [{"tag": "🇺🇸USA·trojan²", "listen": "::", "port": 8443, "protocol": "trojan",
                     "settings": {"clients": [{"password": "x"}]}}],
       "outbounds": [{"protocol": "freedom", "tag": "direct"},
                     {"protocol": "blackhole", "tag": "block"}]}

# ── 开关关（默认）：按入站，家宽入站全走 SOCKS5、其他核不动 ────────────────────
s = st()
sb = m._home_sb_cfg(SB0, s, "sb")
chk(any(ib["tag"] == m.HOME_IN_TAG and ib["type"] == "shadowsocks"
        and ib["network"] == "tcp" for ib in sb["inbounds"]), "关：sb 家宽入站 ss/TCP only")
chk(any(ob["tag"] == m.HOME_OUT_TAG and ob["type"] == "socks"
        and ob["server"] == "home.example" and ob["network"] == "tcp"
        for ob in sb["outbounds"]), "关：sb socks 出站（UDP 关→tcp）")
chk(sb["route"]["rules"] == [{"inbound": [m.HOME_IN_TAG], "outbound": m.HOME_OUT_TAG}],
    "关：sb 只有入站规则")
chk(m._home_xr_cfg(XR0, s, "xray") is None, "关：非家宽核 xray 配置逐字节不变")
chk(m._home_decide(s, m.HOME_IN_TAG, "example.com") == "home", "关：家宽入站→home")
chk(m._home_decide(s, "other", "netflix.com") == "direct", "关：其他入站→direct（规则不生效）")
chk(m._home_decide(s, m.HOME_IN_TAG, "example.com", network="udp") == "reject",
    "关：UDP 关时家宽入站 UDP 拒绝、不直出")

# ── 开关开：按目标域名，两核都注入；家宽入站也按规则 ───────────────────────────
s2 = st(split=True, presets=["ai"])
sb2 = m._home_sb_cfg(SB0, s2, "sb")
xr2 = m._home_xr_cfg(XR0, s2, "xray")
chk(sb2["route"]["rules"][0] == {"action": "sniff"}, "开：sb 先 sniff 拿目标域名")
chk(any(r.get("outbound") == m.HOME_OUT_TAG and "netflix.com" in r.get("domain_suffix", [])
        and "openai.com" in r["domain_suffix"] for r in sb2["route"]["rules"]),
    "开：sb 域名规则含手加+预设")
chk(any(r.get("action") == "reject" and r.get("network") == "udp"
        for r in sb2["route"]["rules"]), "开：sb 命中 UDP 拒绝")
chk(any(ob["tag"] == m.HOME_OUT_TAG for ob in xr2["outbounds"]), "开：xray 也有 socks 出站")
chk(any(r.get("outboundTag") == m.HOME_OUT_TAG
        and "domain:netflix.com" in r.get("domain", [])
        for r in xr2["routing"]["rules"]), "开：xray 域名规则")
chk(any(r.get("outboundTag") == "block" and r.get("network") == "udp"
        for r in xr2["routing"]["rules"]), "开：xray 命中 UDP 丢 block")
chk(all(ib.get("sniffing", {}).get("routeOnly") for ib in xr2["inbounds"]),
    "开：xray 入站开 routeOnly sniffing")
chk(m._home_decide(s2, "other", "www.netflix.com") == "home", "开：其他入站命中→home")
chk(m._home_decide(s2, m.HOME_IN_TAG, "example.com") == "home", "开：家宽入站永远走自己落地")
chk(m._home_decide(s2, "other", "www.netflix.com", network="udp") == "reject",
    "开：命中 UDP 关→reject 不直出")
s3 = st(split=True, udp=True, rules=["9.0.0.0/24"])
chk(m._home_decide(s3, "other", "", "9.0.0.9", "udp") == "home", "开+UDP开：IP段命中 UDP→home")
sb3 = m._home_sb_cfg(SB0, s3, "sb")
chk(any(r.get("ip_cidr") == ["9.0.0.0/24"] for r in sb3["route"]["rules"]), "IP 段规则进 sb")
chk(not any(r.get("action") == "reject" for r in sb3["route"]["rules"]), "UDP 开：无拒绝规则")
chk(any(ib["network"] == "tcp,udp" for ib in sb3["inbounds"] if ib["tag"] == m.HOME_IN_TAG),
    "UDP 开：入站 tcp,udp")

# ── 幂等 / 删除清理 / 无落地机不变 ─────────────────────────────────────────────
chk(m._home_sb_cfg(sb2, s2, "sb") is None, "幂等：重复 apply sb 不变")
chk(m._home_xr_cfg(xr2, s2, "xray") is None, "幂等：重复 apply xray 不变")
back = m._home_sb_cfg(sb2, None, "sb")
chk(json.dumps(back, sort_keys=True) == json.dumps(SB0, sort_keys=True),
    "删除：sb 配置回到原样（含 sniff 清理）")
backx = m._home_xr_cfg(xr2, None, "xray")
chk(json.dumps(backx, sort_keys=True) == json.dumps(XR0, sort_keys=True),
    "删除：xray 配置回到原样（含 sniffing 清理）")
chk(m._home_sb_cfg(SB0, None, "sb") is None and m._home_xr_cfg(XR0, None, "xray") is None,
    "无落地机：两核配置逐字节不变")
# BT 规则在前、家宽在后
json.dump({"enabled": True}, open(m.BT_STATE, "w"))
sb_bt = dict(SB0, route={"rules": [{"action": "sniff"},
                                   {"protocol": ["bittorrent"], "action": "reject"}]})
r = m._home_sb_cfg(sb_bt, s2, "sb")["route"]["rules"]
chk(r[1].get("protocol") == ["bittorrent"] and r[2].get("inbound") == [m.HOME_IN_TAG]
    and r[3].get("network") == "udp",
    "优先级：BT 拒绝在前、家宽入站/分流规则在后")
os.remove(m.BT_STATE)

# ── 链接 / 三格式 / 凭据不外泄 ─────────────────────────────────────────────────
link = m._home_link(landing(name="我家宽带"))
chk(link.startswith("ss://") and "s3cret-pw" not in link and "home.example" not in link,
    "链接只含入站参数、无落地机凭据/地址")
ylines, nodes = m.parse_nodes([link])
chk(len(nodes) == 1 and 'type: "ss"' in ylines[0] and nodes[0][1]["type"] == "ss"
    and nodes[0][1]["name"] == "我家宽带·SOCKS5",
    "节点名「名称·SOCKS5」、不加中转机前缀（前缀带国旗会被地区自动选择组扫进去）")
d = nodes[0][1]
ob = m.mihomo_to_sb_outbound("ss", d)
chk(ob and ob["type"] == "shadowsocks" and ob["method"] == "2022-blake3-aes-128-gcm"
    and "s3cret-pw" not in json.dumps(ob), "sing-box 订阅出站 ss2022、无落地凭据")
line = m.shadowrocket_line(d["name"], d)
chk(line and "= ss,example.com,23456" in line and "s3cret-pw" not in line,
    "小火箭配置行生成、无落地凭据")
chk(m.proto_key(d) == "ss", "proto_key 认 ss")

# ── apply 全流程（mock 校验/重启）：写配置、链接进 NODE_FILE、订阅刷新、删除 ───
json.dump(SB0, open(f"{m.SB_DIR}/config.json", "w"))
json.dump(XR0, open(f"{m.XRAY_DIR}/config.json", "w"))
TAIL = "\n# 订阅链接:\nhttps://sub.example/sub.txt\n"
open(m.NODE_FILE, "w").write("vless://" + "uuid" + "@" + "node.example:443#🇺🇸USA·reality-vision\n" + TAIL)
s4 = st(name="家宽")
ok, errs, lks = m._home_apply(s4)
lk = lks[0] if lks else ""
chk(ok and lk.startswith("ss://"), "apply 成功返回家宽链接")
chk(lk in m.read_saved_links(), "带 # 尾部：家宽链接进链接段、read_saved_links 读得到")
chk(open(m.NODE_FILE).read().endswith(TAIL), "带 # 尾部：订阅链接尾部原样保留")
chk(sub_calls and lk in sub_calls[-1], "订阅刷新含家宽链接")
chk("s3cret-pw" not in open(m.NODE_FILE).read()
    and all("s3cret-pw" not in " ".join(c) for c in sub_calls), "凭据不进链接文件/订阅")
chk(oct(os.stat(m.HOME_STATE).st_mode)[-3:] == "600", "状态文件 0600")
chk("s3cret-pw" in open(f"{m.SB_DIR}/config.json").read(), "凭据只进核心配置")
xr_before = open(f"{m.XRAY_DIR}/config.json").read()
chk(json.loads(xr_before) == XR0, "关模式 xray 配置文件未动")
ok, errs, _ = m._home_apply(None, old_st=s4)
chk(ok and lk not in open(m.NODE_FILE).read(), "删除：链接出 NODE_FILE")
chk(json.load(open(f"{m.SB_DIR}/config.json")) == SB0, "删除：sb 配置复原")
# 聚合：.links 只带节点链接
chk("s3cret-pw" not in lk and "u1" not in lk.split("@")[0].replace("ss://", ""),
    "聚合只拿到 ss 节点链接、拿不到落地机账号")


# ── 加入配置开关 / 错位自愈 / 聚合 .links（1/1 真机：链接写到 # 尾部之后读不到）──
json.dump(SB0, open(f"{m.SB_DIR}/config.json", "w"))
open(m.NODE_FILE, "w").write("vless://" + "uuid" + "@" + "node.example:443#🇺🇸USA·reality-vision\n" + TAIL)
s5 = st(name="us🏠")                                   # 老状态：没有 in_sub 字段 = 开
ok, errs, lk5 = m._home_apply(s5); lk5 = lk5[0]
chk(ok and lk5 in m.read_saved_links(), "老状态无 in_sub：默认加入配置")
m._write_links_file(m.read_saved_links())
chk(lk5 in open(m.LINKS_FILE).read(), "聚合 .links 含家宽 ss 链接")
# 改名：新名进链接段、旧名清掉、尾部保留
s5["landings"][0]["name"] = "新家宽"
ok, errs, lk5b = m._home_apply(s5); lk5b = lk5b[0]
chk(lk5b in m.read_saved_links() and lk5 not in open(m.NODE_FILE).read()
    and open(m.NODE_FILE).read().endswith(TAIL), "带 # 尾部改名：新链接进段、旧的清掉")
# 关加入配置：链接出订阅/.links，核心入站/出站保留
s5["landings"][0]["in_sub"] = False
ok, errs, lk5c = m._home_apply(s5)
chk(ok and lk5c == [] and lk5b not in m.read_saved_links(), "加入配置关：链接出 read_saved_links")
m._write_links_file(m.read_saved_links())
chk(lk5b not in open(m.LINKS_FILE).read(), "加入配置关：.links 也没有家宽链接")
sbcfg = json.load(open(f"{m.SB_DIR}/config.json"))
chk(any(ib["tag"] == m.HOME_IN_TAG for ib in sbcfg["inbounds"])
    and any(ob["tag"] == m.HOME_OUT_TAG for ob in sbcfg["outbounds"]),
    "加入配置关：核心入站/出站照常保留")
chk(m.home_reapply() == [], "加入配置关：home_reapply 返回空、不并进安装链接")
# 分流开 + 加入配置关：规则照常注入（流量仍按规则走家宽）
s5["split"] = True
ok, errs, _ = m._home_apply(s5)
sbcfg = json.load(open(f"{m.SB_DIR}/config.json"))
chk(any(r.get("outbound") == m.HOME_OUT_TAG for r in sbcfg["route"]["rules"]),
    "分流开+加入配置关：分流规则照常生效")
s5["split"] = False
m._home_apply(s5)
# 重新打开：链接回来
s5["landings"][0]["in_sub"] = True
ok, errs, lk5d = m._home_apply(s5); lk5d = lk5d[0]
chk(lk5d in m.read_saved_links(), "加入配置重开：链接回订阅")
# 错位自愈：模拟旧版把链接写到尾部之后
lines = [l for l in open(m.NODE_FILE).read().splitlines() if l != lk5d]
open(m.NODE_FILE, "w").write("\n".join(lines) + "\n" + lk5d + "\n")
chk(lk5d not in m.read_saved_links(), "错位模拟：尾部之后的链接读不到")
m._home_save(s5)
chk(m._home_links_heal() is True and lk5d in m.read_saved_links()
    and open(m.NODE_FILE).read().endswith(TAIL), "自愈：错位链接搬回链接段、尾部保留")
chk(m._home_links_heal() is False, "自愈幂等：已正常不再动")
# 删除：链接段与尾部都不留
ok, errs, _ = m._home_apply(None, old_st=s5)
chk(ok and lk5d not in open(m.NODE_FILE).read()
    and open(m.NODE_FILE).read().endswith(TAIL), "带 # 尾部删除：链接清干净、尾部保留")


# ── 多落地：逐个添加/删除、ss2022、老状态迁移 ──────────────────────────────────
json.dump(SB0, open(f"{m.SB_DIR}/config.json", "w"))
json.dump(XR0, open(f"{m.XRAY_DIR}/config.json", "w"))
open(m.NODE_FILE, "w").write("vless://" + "uuid" + "@" + "node.example:443#🇺🇸USA·reality-vision\n" + TAIL)
multi = {"landings": [landing(name="us🏠"),
                      landing(id="2", server="jp.example", username="u2", password="pw2-secret",
                              name="jp🏠", in_port=23457,
                              in_password="BBBBBBBBBBBBBBBBBBBBBB==")],
         "split": True, "rules": ["netflix.com"], "presets": [], "split_target": "2"}
ok, errs, mlks = m._home_apply(multi)
chk(ok and len(mlks) == 2 and all(l in m.read_saved_links() for l in mlks),
    "多落地：两个家宽链接都进订阅")
sbcfg = json.load(open(f"{m.SB_DIR}/config.json"))
chk({ib["tag"] for ib in sbcfg["inbounds"]} >= {m.HOME_IN_TAG, m.HOME_IN_TAG + "-2"}
    and all(ib.get("method") == "2022-blake3-aes-128-gcm"
            for ib in sbcfg["inbounds"] if ib["tag"].startswith(m.HOME_IN_TAG)),
    "多落地：两个 ss2022 入站")
chk(any(r.get("outbound") == m.HOME_OUT_TAG + "-2" and "netflix.com" in r.get("domain_suffix", [])
        for r in sbcfg["route"]["rules"]), "多落地：分流命中走指定出口（第二个）")
chk(m._home_decide(multi, m.HOME_IN_TAG + "-2", "example.com") == "home",
    "多落地：第二个家宽入站走自己落地")
m._write_links_file(m.read_saved_links())
chk(all(l in open(m.LINKS_FILE).read() and "pw2-secret" not in l for l in mlks),
    "多落地：聚合 .links 带两条 ss 链接、无凭据")
# 逐个删除第二个：第一个入站/节点/分流保留，分流出口回落第一个
one = json.loads(json.dumps(multi)); one["landings"] = one["landings"][:1]
ok, errs, olks = m._home_apply(one, old_st=multi)
sbcfg = json.load(open(f"{m.SB_DIR}/config.json"))
chk(ok and len(olks) == 1 and olks[0] in m.read_saved_links()
    and mlks[1] not in open(m.NODE_FILE).read(),
    "逐个删除：只撤被删落地的链接")
chk(any(ib["tag"] == m.HOME_IN_TAG for ib in sbcfg["inbounds"])
    and not any(ib["tag"] == m.HOME_IN_TAG + "-2" for ib in sbcfg["inbounds"])
    and any(r.get("outbound") == m.HOME_OUT_TAG for r in sbcfg["route"]["rules"]),
    "逐个删除：其余落地入站/分流保留，出口回落第一个")
# ss2022 三格式
ylines, nodes = m.parse_nodes([mlks[0]])
chk(nodes[0][1]["cipher"] == "2022-blake3-aes-128-gcm"
    and m.mihomo_to_sb_outbound("ss", nodes[0][1])["method"] == "2022-blake3-aes-128-gcm"
    and "encrypt-method=2022-blake3-aes-128-gcm" in m.shadowrocket_line(nodes[0][1]["name"], nodes[0][1]),
    "ss2022：mihomo/sing-box/小火箭三格式一致")
chk(m._home_display_names([landing(name=""), landing(id="2", name="")]) == ["¹SOCKS5", "²SOCKS5"]
    and m._home_display_names([landing(name="us🏠"), landing(id="2", name="us🏠")])
        == ["¹us🏠·SOCKS5", "²us🏠·SOCKS5"]
    and m._home_display_names([landing(name="us🏠"), landing(id="2", name="jp🏠")])
        == ["us🏠·SOCKS5", "jp🏠·SOCKS5"],
    "多落地：同名统一加上标 ¹² 区分、没撞名保持本名")
# 老单落地状态迁移：凭据/名字/开关不丢，入口换 ss2022 新密钥，端口不变
legacy = {"server": "home.example", "port": 1080, "username": "u1", "password": "s3cret-pw",
          "name": "us🏠", "split": True, "udp": False, "in_sub": True,
          "rules": ["netflix.com"], "presets": ["ai"], "core": "sb", "in_port": 23456,
          "in_password": "old-classic-pw", "method": "aes-256-gcm", "link": "ss://old"}
json.dump(legacy, open(m.HOME_STATE, "w"))
mig = m._home_load()
ml = mig["landings"][0]
chk(len(mig["landings"]) == 1 and ml["name"] == "us🏠" and ml["password"] == "s3cret-pw"
    and ml["in_port"] == 23456 and mig["split"] is True and mig["rules"] == ["netflix.com"]
    and mig["presets"] == ["ai"], "迁移：老单落地凭据/名字/开关/规则不丢")
chk(ml["method"] == "2022-blake3-aes-128-gcm" and ml["in_password"] != "old-classic-pw"
    and len(__import__("base64").b64decode(ml["in_password"])) == 16,
    "迁移：入口换 ss2022 定长密钥")
chk(m._home_load()["landings"][0]["in_password"] == ml["in_password"],
    "迁移：新密钥落盘稳定、重复加载不换")
chk(oct(os.stat(m.HOME_STATE).st_mode)[-3:] == "600", "迁移：状态文件仍 0600")
# 自愈走迁移全流程：核心配置换 ss2022、链接进订阅
json.dump(SB0, open(f"{m.SB_DIR}/config.json", "w"))
json.dump(legacy, open(m.HOME_STATE, "w"))
open(m.NODE_FILE, "w").write("vless://" + "uuid" + "@" + "node.example:443#🇺🇸USA·reality-vision\n" + TAIL)
chk(m._home_links_heal() is True, "自愈：老状态迁移触发应用")
sbcfg = json.load(open(f"{m.SB_DIR}/config.json"))
chk(any(ib.get("method") == "2022-blake3-aes-128-gcm" for ib in sbcfg["inbounds"])
    and any(l.startswith("ss://") for l in m.read_saved_links()),
    "自愈：核心 ss2022 入站 + 家宽链接进订阅")
chk(m._home_links_heal() is False, "自愈：迁移后幂等")
ok, errs, _ = m._home_apply(None, old_st=m._home_load())
chk(ok and not os.path.exists(m.HOME_STATE), "删最后一个：状态文件清理")

# ── 解析/规范化 ────────────────────────────────────────────────────────────────
p = m._home_parse_link("socks5://user:p%40ss" + "@" + "home.example:1080")
chk(p == {"server": "home.example", "port": 1080, "username": "user", "password": "p@ss"},
    "粘贴 socks5:// 链接解析（含转义密码）")
chk(m._home_parse_link("user:pass" + "@" + "home.example:1080")["port"] == 1080, "无 scheme 也能解析")
chk(m._home_parse_link("https://node.example") is None, "非 socks 链接拒绝")
chk(m._home_norm_rule("*.Netflix.COM.") == "netflix.com", "规则规范化 *.+大小写")
chk(m._home_norm_rule("9.0.0.9/24") == "9.0.0.0/24", "IP 段规范化")
chk(m._home_norm_rule("not a domain") is None and m._home_norm_rule("") is None, "坏规则拒绝")
chk(m._home_clean_name("a·b#c") == "a b c" and m._home_clean_name("") == ""
    and m._home_clean_name("家宽") == "" and m._home_clean_name("us·SOCKS5") == "us",
    "节点名清洗：没填/老默认家宽为空、完整名不叠后缀")
chk(m._home_node_name("") == "SOCKS5" and m._home_node_name("家宽") == "SOCKS5"
    and m._home_node_name("家宽2") == "SOCKS5" and m._home_node_name("SOCKS5-2") == "SOCKS5" and m._home_node_name("us🏠") == "us🏠·SOCKS5"
    and m._link_name(m._home_link(landing(name=""))) == "SOCKS5",
    "节点名规格：没填=SOCKS5，填了=名称·SOCKS5，存量老默认自动改名")
chk(m._home_valid_server("home.example") and not m._home_valid_server("bad host"),
    "落地机地址校验")

# ── 本地 SOCKS5 服务端模拟：认证、CONNECT 出口、错密码、UDP ────────────────────
# 目标服务器记录连接来源；SOCKS5 服务端在 127.0.0.1 上转发，验证握手/认证/转发路径。
seen = []
target = socket.socket(); target.bind(("127.0.0.1", 0)); target.listen(5)
tport = target.getsockname()[1]
def target_loop():
    while True:
        try: c, addr = target.accept()
        except OSError: return
        seen.append(addr)
        data = c.recv(1024)
        c.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 7\r\n\r\n1.2.3.4")
        c.close()
threading.Thread(target=target_loop, daemon=True).start()

def socks_server(port_holder, udp_ok=True):
    srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(5)
    port_holder.append(srv.getsockname()[1])
    while True:
        try: c, _ = srv.accept()
        except OSError: return
        threading.Thread(target=socks_conn, args=(c, udp_ok), daemon=True).start()

def socks_conn(c, udp_ok):
    try:
        ver, n = c.recv(2)
        methods = c.recv(n)
        if 2 in methods:
            c.sendall(b"\x05\x02")
            av, ul = c.recv(2); user = c.recv(ul)
            pl = c.recv(1)[0]; pw = c.recv(pl)
            if user != b"u1" or pw != b"s3cret-pw":
                c.sendall(b"\x01\x01"); c.close(); return
            c.sendall(b"\x01\x00")
        else:
            c.sendall(b"\x05\x00")
        head = c.recv(4)
        cmd, atyp = head[1], head[3]
        if atyp == 1: host = socket.inet_ntoa(c.recv(4))
        elif atyp == 3: host = c.recv(c.recv(1)[0]).decode()
        else: host = socket.inet_ntop(socket.AF_INET6, c.recv(16))
        dport = int.from_bytes(c.recv(2), "big")
        if cmd == 3:                                   # UDP ASSOCIATE
            if not udp_ok:
                c.sendall(b"\x05\x07\x00\x01\x00\x00\x00\x00\x00\x00"); c.close(); return
            relay = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            relay.bind(("127.0.0.1", 0))
            rp = relay.getsockname()[1]
            c.sendall(b"\x05\x00\x00\x01\x7f\x00\x00\x01" + rp.to_bytes(2, "big"))
            relay.settimeout(5)
            data, cli = relay.recvfrom(2048)
            # 解 SOCKS UDP 头 → 转发 DNS 到本地假 DNS（直接回一个带事务 ID 的应答）
            relay.sendto(b"\x00\x00\x00\x01\x01\x01\x01\x01\x00\x35"
                         b"\x12\x34\x81\x80" + b"\x00" * 8, cli)
            relay.close(); c.close(); return
        up = socket.create_connection(("127.0.0.1", tport), timeout=5)
        c.sendall(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")
        def pump(a, b):
            try:
                while True:
                    data = a.recv(4096)
                    if not data: break
                    b.sendall(data)
            except OSError: pass
            try: b.shutdown(socket.SHUT_WR)
            except OSError: pass
        threading.Thread(target=pump, args=(c, up), daemon=True).start()
        pump(up, c)
    except Exception:
        pass
    finally:
        try: c.close()
        except OSError: pass

holder = []
threading.Thread(target=socks_server, args=(holder,), daemon=True).start()
while not holder: pass
sport = holder[0]
sim = landing(server="127.0.0.1", port=sport)
body = m._home_http_via(sim, "example.com", 80, "/", False)
chk(body == "1.2.3.4", "模拟：经 SOCKS5 拿到出口应答")
chk(seen and seen[-1][0] == "127.0.0.1", "模拟：目标看到的来源是落地机一侧")
try:
    m._socks5_connect("127.0.0.1", sport, "u1", "wrong", "example.com", 80, 5)
    chk(False, "模拟：错密码应被拒绝")
except ValueError as e:
    chk("账号或密码不对" in str(e), "模拟：错密码明确报错、不回退")
try:                                   # 某些容器禁 UDP，连 loopback 都发不出去——那种环境跳过
    _u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    _u.sendto(b"x", ("127.0.0.1", 9)); _u.close()
    chk(m._home_udp_test(sim) is True, "模拟：UDP ASSOCIATE 通")
except PermissionError:
    print("  – 模拟：UDP ASSOCIATE（本环境禁 UDP，跳过）")
holder2 = []
threading.Thread(target=socks_server, args=(holder2, False), daemon=True).start()
while not holder2: pass
chk(m._home_udp_test(landing(server="127.0.0.1", port=holder2[0])) is False,
    "模拟：商家不支持 UDP 时如实报不通")
try:
    m._socks5_connect("127.0.0.1", 1, "u1", "x", "example.com", 80, 3)
    chk(False, "模拟：落地机不可达应报错")
except Exception as e:
    chk(isinstance(e, ConnectionRefusedError), "模拟：不可达明确报错")


# ── 菜单 9 布局（仓库主人规格）：顶层 1添加/2管理/3分流子菜单/4写入订阅配置 ──
json.dump(SB0, open(f"{m.SB_DIR}/config.json", "w"))
json.dump(XR0, open(f"{m.XRAY_DIR}/config.json", "w"))
open(m.NODE_FILE, "w").write("vless://" + "uuid" + "@" + "node.example:443#🇺🇸USA·reality-vision\n" + TAIL)
menu_st = {"landings": [landing(name="us🏠"),
                        landing(id="2", server="jp.example", username="u2", password="pw2-secret",
                                name="jp🏠", in_port=23457,
                                in_password="AAAAAAAAAAAAAAAAAAAAAQ==")],
           "split": False, "rules": ["netflix.com"], "presets": [], "split_target": "2"}
ok, errs, menu_lks = m._home_apply(menu_st)
chk(ok and len(menu_lks) == 2, "菜单布局准备：两个落地都写入订阅")

def drive_menu(answers):
    """喂一串菜单输入跑 home_menu，返回屏上文字。"""
    queue = list(answers)
    old_ask = m._ask
    m._ask = lambda prompt="": queue.pop(0)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            m.home_menu()
    finally:
        m._ask = old_ask
    chk(not queue, f"菜单输入全部消费 {answers}")
    return buf.getvalue()

out = drive_menu(["3", "0", "0"])
top = ["1. 添加新落地（逐个添加，可加多个）",
       "2. 管理落地（选择一个：修改/改名/开关/测试/删除）　当前：2 个",
       "3. 按目标域名分流规则出口　当前：关",
       "4. 写入订阅配置　当前：开",
       "0. 返回"]
chk(all(t in out for t in top)
    and [out.index(t) for t in top] == sorted(out.index(t) for t in top),
    "菜单9顶层顺序/当前值：1添加 2管理(2个) 3分流(关) 4写入订阅(开) 0返回")
sub = ["1. 分流开关　当前：关",
       "2. 分流规则（增删/预设）　当前：1 条",
       "3. 分流出口（规则命中走哪个落地）　当前：jp🏠·SOCKS5"]
chk(all(t in out for t in sub)
    and [out.index(t) for t in sub] == sorted(out.index(t) for t in sub),
    "菜单9→3子菜单顺序/当前值：1分流开关(关) 2分流规则(1条) 3分流出口(jp🏠·SOCKS5)")
# 分流开关在子菜单里拨：顶层第 3 项当前值跟着变
out = drive_menu(["3", "1", "0", "0"])
chk(m._home_load()["split"] is True and "1. 分流开关　当前：开" in out
    and "3. 按目标域名分流规则出口　当前：开" in out,
    "菜单9→3→1 开分流：子菜单/顶层当前值都变开")
out = drive_menu(["3", "3", "1", "0", "3", "3", "2", "0", "0"])
chk(m._home_load()["split_target"] == "2"
    and "3. 分流出口（规则命中走哪个落地）　当前：us🏠·SOCKS5" in out,
    "菜单9→3→3 改分流出口：当前值显示新落地名")
drive_menu(["3", "1", "0", "0"])
chk(m._home_load()["split"] is False, "菜单9→3→1 关分流")
# 顶层写入订阅配置：全有全无
out = drive_menu(["4", "0"])
chk(all(l["in_sub"] is False for l in m._home_load()["landings"])
    and not any(l.startswith("ss://") for l in m.read_saved_links())
    and "4. 写入订阅配置　当前：关" in out,
    "菜单9→4 关：全部落地一起移出订阅、顶层当前值关")
sbcfg = json.load(open(f"{m.SB_DIR}/config.json"))
chk({ib["tag"] for ib in sbcfg["inbounds"]} >= {m.HOME_IN_TAG, m.HOME_IN_TAG + "-2"},
    "菜单9→4 关：核心入站照常保留")
out = drive_menu(["4", "0"])
chk(all(l["in_sub"] is True for l in m._home_load()["landings"])
    and sum(1 for l in m.read_saved_links() if l.startswith("ss://")) == 2
    and "4. 写入订阅配置　当前：开" in out,
    "菜单9→4 开：全部落地一起写入订阅、顶层当前值开")
# 单落地开关拨出的混合状态：顶层如实报部分，拨一次收成全开
mixed = m._home_load(); mixed["landings"][1]["in_sub"] = False
m._home_apply(mixed)
chk(m._home_sub_state(m._home_load()) == "部分（1/2）", "混合状态：顶层报部分（1/2）、不擅自增删")
out = drive_menu(["4", "0"])
chk("4. 写入订阅配置　当前：部分（1/2）" in out
    and all(l["in_sub"] is True for l in m._home_load()["landings"]),
    "混合状态拨顶层开关：未全开 → 全部写入")
# 管理落地子菜单：单落地加入配置开关保留作精细控制，编号 1修改…6删除
out = drive_menu(["2", "1", "4", "0", "0"])
chk("4. 加入配置（写入订阅）　当前：开" in out and "5. 连通测试（出口 IP/地区/UDP）" in out
    and "6. 删除这个落地" in out
    and m._home_load()["landings"][0]["in_sub"] is False
    and m._home_load()["landings"][1]["in_sub"] is True
    and "4. 写入订阅配置　当前：部分（1/2）" in out,
    "管理落地子菜单：单落地加入配置可单独关，顶层随之报部分（1/2）")
out = drive_menu(["2", "1", "4", "0", "0"])
chk(all(l["in_sub"] is True for l in m._home_load()["landings"])
    and "4. 写入订阅配置　当前：开" in out,
    "单落地加入配置再开：顶层回到全开")
# 写入订阅关着时新加落地跟随关；打开后全部一起进
drive_menu(["4", "0"])
old_port, old_show = m.next_port, m._home_show_test
m.next_port = lambda proto="tcp": 23458
m._home_show_test = lambda st_, landing_: True
queue = ["socks5://u3:pw3-secret" + "@" + "kr.example:1080", "kr🏠"]
old_ask = m._ask; m._ask = lambda prompt="": queue.pop(0)
buf = io.StringIO()
try:
    with contextlib.redirect_stdout(buf):
        added = m._home_add_or_edit(m._home_load())
finally:
    m._ask, m.next_port, m._home_show_test = old_ask, old_port, old_show
chk(added and len(added["landings"]) == 3
    and added["landings"][2]["in_sub"] is False
    and not any(l.startswith("ss://") for l in m.read_saved_links())
    and "菜单 9 → 4 打开" in buf.getvalue(),
    "写入订阅关着时新加落地：跟随关、不进订阅，屏上指到菜单9→4")
drive_menu(["4", "0"])
chk(all(l["in_sub"] is True for l in m._home_load()["landings"])
    and sum(1 for l in m.read_saved_links() if l.startswith("ss://")) == 3,
    "再开顶层开关：三个落地一起写入订阅")
# 第一个落地默认写入订阅
m._home_apply(None, old_st=m._home_load())
m.next_port = lambda proto="tcp": 23456
m._home_show_test = lambda st_, landing_: True
queue = ["socks5://u1:s3cret-pw" + "@" + "home.example:1080", ""]
m._ask = lambda prompt="": queue.pop(0)
try:
    with contextlib.redirect_stdout(io.StringIO()):
        first = m._home_add_or_edit(None)
finally:
    m._ask, m.next_port, m._home_show_test = old_ask, old_port, old_show
chk(first and first["landings"][0]["in_sub"] is True
    and any(l.startswith("ss://") and m._link_name(l) == "SOCKS5"
            for l in m.read_saved_links()),
    "第一个落地：默认写入订阅配置开、没填名节点名 SOCKS5")
m._home_apply(None, old_st=m._home_load())
# docs 编号同步（README 只挂文档链接、无菜单布局）
doc09 = open(os.path.join(ROOT, "docs", "09-home-egress.md"), encoding="utf-8").read()
chk("9 → 3 → 1" in doc09 and "9 → 3 → 2" in doc09 and "9 → 3 → 3" in doc09
    and "`9 → 4`" in doc09 and "9 → 5" not in doc09 and "加入配置" in doc09,
    "docs/09 菜单编号同步：分流 9→3 子菜单、写入订阅 9→4")


# ── 节点名无中转前缀 / 存量带前缀自愈 / 自动选择组排除 / 聚合重名 ──────────────
# 存量：NODE_FILE 里是旧版带前缀链接、状态 link 记的也是旧链接 → 自愈换新名、不留双份
json.dump(SB0, open(f"{m.SB_DIR}/config.json", "w"))
old_landing = landing(name="us🏠")
old_link = m._home_link(old_landing).replace("us", "%F0%9F%87%BA%F0%9F%87%B82%C2%B7us", 1)
old_st = {"landings": [dict(old_landing, link=old_link)], "split": False,
          "rules": [], "presets": [], "split_target": "1"}
json.dump(old_st, open(m.HOME_STATE, "w"))
open(m.NODE_FILE, "w").write(
    "vless://" + "uuid" + "@" + "node.example:443#🇺🇸USA·reality-vision\n"
    + old_link + "\n" + TAIL)
chk(m._home_links_heal() is True, "自愈：带中转前缀的旧家宽链接被替换")
saved = m.read_saved_links()
chk(old_link not in open(m.NODE_FILE).read()
    and sum(1 for l in saved if l.startswith("ss://")) == 1
    and m._link_name([l for l in saved if l.startswith("ss://")][0]) == "us🏠·SOCKS5",
    "自愈后只有一条无前缀家宽链接（名称·SOCKS5）、尾部保留")
chk(open(m.NODE_FILE).read().endswith(TAIL), "自愈改名：订阅链接尾部原样保留")
chk(m._home_links_heal() is False, "自愈改名幂等")
m._home_apply(None, old_st=m._home_load())

# 自动选择组排除：名字带地区词的家宽也不进国家组/其他/全部自动选择，手动 select 保留
jp_home = ("ss", {"name": "日本家宽", "type": "ss", "cipher": "2022-blake3-aes-128-gcm",
                  "server": "example.com", "port": 23456, "password": "AAAAAAAAAAAAAAAAAAAAAA=="})
pool = [("vless", {"name": "🇯🇵JP·reality-vision", "type": "vless"}),
        ("vless", {"name": "🇯🇵JP·hy2", "type": "vless"}),
        ("vless", {"name": "🇺🇸USA·reality-vision", "type": "vless"}),
        ("vless", {"name": "🇺🇸USA·hy2", "type": "vless"}), jp_home]
names_pool = m._node_names(pool)
home_nm = m._home_names(pool)
chk(home_nm == {"日本家宽"}, "家宽节点按 ss2022 识别（不靠名字）")
present = m.detect_countries(names_pool, home_nm)
chk(all("日本家宽" not in mem for _, _, mem in present)
    and any(g == "🇯🇵日本自动选择" for g, _, _ in present),
    "国家检测：家宽不进日本组、也不凑阈值")
chk("日本家宽" not in m.other_members(names_pool, present, home_nm),
    "漏网组（其他自动选择）不收家宽")
sb_objs, _ = m._sb_country_groups(names_pool, (), home_nm)
chk(all("日本家宽" not in o["outbounds"] for o in sb_objs),
    "sing-box 国家/其他 urltest 组不含家宽")
mh_groups, _ = m._mihomo_country(names_pool, (), home_nm)
chk("exclude-filter" in mh_groups and "日本家宽" in mh_groups,
    "mihomo 国家组带 exclude-filter 精确排家宽")
tpl_mh = open(os.path.join(ROOT, "sub-template.yaml"), encoding="utf-8").read()
iso = m._mihomo_cn_isolate(tpl_mh, names_pool, home_nm)
all_auto = [l for l in iso.splitlines() if "全部自动选择" in l and "url-test" in l or "URLTEST_COMMON" in l and "全部自动选择" in l]
chk(any("日本家宽" in l for l in iso.splitlines() if "全部自动选择" in l),
    "mihomo 全部自动选择（url-test）排除家宽")
chk(not any("日本家宽" in l for l in iso.splitlines() if "OpenAI" in l),
    "mihomo select 服务组保留手动选家宽（不加排除）")
sr_groups, _ = m._sr_country_groups(names_pool, (), regex=False, exclude=home_nm)
chk("日本家宽" not in sr_groups, "小火箭国家/其他组显式成员不含家宽")
sr_groups_rx, _ = m._sr_country_groups(names_pool, (), regex=True, exclude=home_nm)
chk("日本家宽" in sr_groups_rx and "(?!" in sr_groups_rx,
    "小火箭 regex 模式国家组负向前瞻排家宽")
tpl_sr = open(os.path.join(ROOT, "shadowrocket-template.conf"), encoding="utf-8").read()
sr_iso = m._sr_cn_isolate(tpl_sr, names_pool, regex=False, exclude=home_nm)
chk(any(l.startswith("♻️全部自动选择") and "日本家宽" not in l and "🇯🇵JP·hy2" in l
        for l in sr_iso.splitlines()),
    "小火箭全部自动选择显式成员不含家宽")
chk(any(l.startswith("🧠OpenAI") and "policy-regex-filter=.*" in l for l in sr_iso.splitlines()),
    "小火箭 select 服务组保留 .* 手动选家宽")

# 回归（2027-01-01 真机）：无中国节点+有家宽时，🎯直连 不能引用没生成的
# 🇨🇳中国自动选择——#1267 为排家宽让隔离逻辑在无中国节点时也跑，直连分支没设防，
# 往直连里插了中国组引用但组本身只在有中国节点时才生成，FlClash 整份配置加载失败。
chk(m.CN_GROUP not in mh_groups and m.CN_GROUP not in iso,
    "无中国节点+有家宽：mihomo 不生成也不引用中国自动选择组")
chk(m.CN_GROUP not in sr_groups and m.CN_GROUP not in sr_iso,
    "无中国节点+有家宽：小火箭不生成也不引用中国自动选择组")
chk(all(o["tag"] != m.CN_GROUP for o in sb_objs),
    "无中国节点+有家宽：sing-box 不生成中国自动选择组")
# 有中国节点时照常：组生成、直连引用它
cn_pool = names_pool + ["🇨🇳CN·hy2"]
mh_cn, _ = m._mihomo_country(cn_pool, (), home_nm)
iso_cn = m._mihomo_cn_isolate(tpl_mh, cn_pool, home_nm)
sr_cn = m._sr_cn_isolate(tpl_sr, cn_pool, regex=False, exclude=home_nm)
chk(m.CN_GROUP in mh_cn and m.CN_GROUP in iso_cn and m.CN_GROUP in sr_cn,
    "有中国节点：mihomo/小火箭中国组生成且直连引用照常")

# 聚合重名：两台同名落地聚合后自动加 ¹² 区分（_dedup_names 现有机制）
l1 = m._home_link(landing(name="us🏠"), host="a.example")
l2 = m._home_link(landing(name="us🏠", in_port=23457), host="b.example")
agg = m.aggregated_links([l1, l2])
agg_names = [m._link_name(u) for u in agg]
chk(set(agg_names) == {"¹us🏠·SOCKS5", "²us🏠·SOCKS5"},
    f"聚合两台同名落地：自动加上标区分 {agg_names}")


# ── 同名去重上标：单机双 SOCKS5 / 存量旧去重名自愈 / 聚合重新编号 ──────────────
json.dump(SB0, open(f"{m.SB_DIR}/config.json", "w"))
open(m.NODE_FILE, "w").write("vless://" + "uuid" + "@" + "node.example:443#🇺🇸USA·reality-vision\n" + TAIL)
dup_st = {"landings": [landing(name=""), landing(id="2", server="jp.example", name="SOCKS5-2",
                                               in_port=23457,
                                               in_password="AAAAAAAAAAAAAAAAAAAAAA==")],
          "split": False, "rules": [], "presets": [], "split_target": "1"}
ok, errs, dlks = m._home_apply(dup_st)
chk(ok and [m._link_name(u) for u in dlks] == ["¹SOCKS5", "²SOCKS5"]
    and all(u in m.read_saved_links() for u in dlks),
    "单机双没填名（含存量 SOCKS5-2）：订阅链接 ¹SOCKS5/²SOCKS5")
chk([l["link"] for l in dup_st["landings"]] == dlks,
    "单机双 SOCKS5：状态 link 与订阅链接一致（上标名）")
m._write_links_file(m.read_saved_links())
chk(all(u in open(m.LINKS_FILE).read() for u in dlks),
    "单机双 SOCKS5：聚合 .links 带上标名链接")
# 自动选择组排除不受上标改名影响（按 ss2022 识别）
_, dup_nodes = m.parse_nodes(dlks)
chk(m._home_names(dup_nodes) == {"¹SOCKS5", "²SOCKS5"},
    "上标名家宽仍按 ss2022 识别（自动组排除不靠名字）")
# 聚合：两台各两个没填名 → 剥旧上标重新编号 ¹²³⁴，不叠 ¹¹
agg2 = m.aggregated_links(dlks + [u.replace("example.com", "b.example") for u in dlks])
chk([m._link_name(u) for u in agg2 if u.startswith("ss://")]
    == ["¹SOCKS5", "²SOCKS5", "³SOCKS5", "⁴SOCKS5"],
    "聚合两台各双 SOCKS5：重新编号 ¹²³⁴SOCKS5、不叠上标")
# 删掉一个：剩下的回到本名 SOCKS5
one_dup = json.loads(json.dumps(dup_st)); one_dup["landings"] = one_dup["landings"][:1]
ok, errs, olks2 = m._home_apply(one_dup, old_st=dup_st)
chk(ok and [m._link_name(u) for u in olks2] == ["SOCKS5"]
    and not any(m._link_name(u) == "²SOCKS5" for u in m.read_saved_links()),
    "逐个删除后：剩余落地回到本名 SOCKS5")
m._home_apply(None, old_st=m._home_load())

# ── 分流规则三类：域名/IP、geosite、geoip（2027-01-01 仓库主人规格）────────────
chk(m._home_norm_geo("geosite", "claude") == ("anthropic", "claude 对应 anthropic 类别"),
    "geo 类别别名：claude→anthropic（rules 仓库无 claude 类别）")
chk(m._home_norm_geo("geosite", "geosite:OpenAI") == ("openai", "")
    and m._home_norm_geo("geoip", "US") == ("us", "")
    and m._home_norm_geo("geosite", "category-ai-!cn") == ("category-ai-!cn", ""),
    "geo 类别规范化：去前缀/小写/带 ! 的类别")
chk(m._home_norm_geo("geosite", "bad name!") == (None, "")
    and m._home_norm_geo("geoip", "") == (None, ""), "geo 类别名不合法拒绝")
chk(m._home_parse_batch("openai, claude，netflix.com;us  openai")
    == ["openai", "claude", "netflix.com", "us"], "批量输入：逗号/中文逗号/分号/空格分隔去重")
chk(m._home_rule_split(["netflix.com", "9.0.0.0/24", "geosite:openai", "geoip:us"])
    == (["netflix.com"], ["9.0.0.0/24"], ["openai"], ["us"]), "规则四分组")

geo_st = st(split=True, rules=["netflix.com", "geosite:openai", "geosite:anthropic", "geoip:us"])
sb_geo = m._home_sb_cfg(SB0, geo_st, "sb")
rsets = {r["tag"]: r for r in sb_geo["route"].get("rule_set", [])}
chk(set(rsets) == {"home-geo-geosite-openai", "home-geo-geosite-anthropic", "home-geo-geoip-us"}
    and rsets["home-geo-geosite-openai"]["url"].endswith("/geo/geosite/openai.srs")
    and rsets["home-geo-geoip-us"]["url"].endswith("/geo/geoip/us.srs")
    and all(r["type"] == "remote" and r["format"] == "binary"
            and r["download_detour"] == "direct" and r["update_interval"] == "24h"
            for r in rsets.values()),
    "geo：sb 远程 rule_set 拉 bgpeer/rules 的 srs（直连下载、24h 更新）")
chk(any(r.get("rule_set") and r.get("outbound") == m.HOME_OUT_TAG
        for r in sb_geo["route"]["rules"])
    and any(r.get("rule_set") and r.get("network") == "udp" and r.get("action") == "reject"
            for r in sb_geo["route"]["rules"]),
    "geo：sb 命中走家宽、UDP 关时命中 UDP 拒绝")
chk(sb_geo["experimental"]["cache_file"]["enabled"] is True, "geo：sb 开 cache_file 持久化规则集")
chk(m._home_sb_cfg(sb_geo, geo_st, "sb") is None, "geo：sb 重复 apply 幂等")
# cn-block 的规则集不被家宽清理误伤
sb_cn = json.loads(json.dumps(sb_geo))
sb_cn["route"]["rule_set"].append({"type": "remote", "tag": "cnblk-cn-site",
                                   "format": "binary", "url": "https://sub.example/cn.srs"})
sb_cn["route"]["rules"].append({"rule_set": "cnblk-cn-site", "action": "reject"})
back_geo = m._home_sb_cfg(sb_cn, None, "sb")
chk([r["tag"] for r in back_geo["route"]["rule_set"]] == ["cnblk-cn-site"]
    and back_geo["experimental"]["cache_file"]["enabled"] is True,
    "geo：删家宽只撤 home-geo 规则集，cn-block 的保留、cache_file 不撤")
back_geo2 = m._home_sb_cfg(sb_geo, None, "sb")
chk(json.dumps(back_geo2, sort_keys=True) == json.dumps(SB0, sort_keys=True),
    "geo：删家宽 sb 回到原样（rule_set/cache_file/sniff 全清）")

xr_geo = m._home_xr_cfg(XR0, geo_st, "xray")
chk(any("geosite:openai" in r.get("domain", []) and "geosite:anthropic" in r["domain"]
        and r.get("outboundTag") == m.HOME_OUT_TAG for r in xr_geo["routing"]["rules"])
    and any("geoip:us" in r.get("ip", []) and r.get("outboundTag") == m.HOME_OUT_TAG
            for r in xr_geo["routing"]["rules"]),
    "geo：xray routing 写 geosite:/geoip: 引用走家宽")
chk(any("geosite:openai" in r.get("domain", []) and r.get("outboundTag") == "block"
        and r.get("network") == "udp" for r in xr_geo["routing"]["rules"]),
    "geo：xray UDP 关时命中 UDP 丢 block")
xr_degraded = m._home_xr_cfg(XR0, geo_st, "xray", geo=False)
chk(not any("geosite:" in e or "geoip:" in e
            for r in xr_degraded["routing"]["rules"]
            for e in r.get("domain", []) + r.get("ip", []))
    and any("domain:netflix.com" in r.get("domain", [])
            for r in xr_degraded["routing"]["rules"]),
    "geo：xray 降级去掉 geo 引用、域名规则保留")
chk(m._home_xr_cfg(xr_geo, geo_st, "xray") is None, "geo：xray 重复 apply 幂等")
chk(json.dumps(m._home_xr_cfg(xr_geo, None, "xray"), sort_keys=True)
    == json.dumps(XR0, sort_keys=True), "geo：删家宽 xray 回到原样")

# dat 补齐：缺了下载、齐了不重复下、下载失败且无 dat 返回 False
dl_calls = []
def fake_dl(url, dest):
    dl_calls.append(url)
    with open(dest, "wb") as f:
        f.write(b"x" * 200000)
old_dl = m._dl_gh; m._dl_gh = fake_dl
chk(m._home_ensure_dat(["geosite", "geoip"]) is True and len(dl_calls) == 2
    and os.path.exists(f"{m.XRAY_DIR}/geosite.dat")
    and os.path.exists(f"{m.XRAY_DIR}/geoip.dat"), "geo：dat 缺失自动下载到 XRAY_DIR")
chk(m._home_ensure_dat(["geosite", "geoip"]) is True and len(dl_calls) == 2,
    "geo：dat 新鲜不重复下载")
os.remove(f"{m.XRAY_DIR}/geoip.dat")
m._dl_gh = lambda url, dest: (_ for _ in ()).throw(RuntimeError("net down"))
chk(m._home_ensure_dat(["geoip"]) is False, "geo：dat 下载失败且无旧 dat 返回 False（降级）")
m._dl_gh = old_dl

# apply 降级：xray 校验因 geo 引用失败 → 去掉 geo 重试成功，sing-box 侧照常
json.dump(SB0, open(f"{m.SB_DIR}/config.json", "w"))
json.dump(XR0, open(f"{m.XRAY_DIR}/config.json", "w"))
open(m.NODE_FILE, "w").write("vless://" + "uuid" + "@" + "node.example:443#🇺🇸USA·reality-vision\n" + TAIL)
old_check, old_ensure = m.core_check, m._home_ensure_dat
m._home_ensure_dat = lambda kinds: True
def geo_check(binp, path):
    return (False, "geosite not found") if "geosite:" in open(path).read() else (True, "")
m.core_check = geo_check
ok, errs, _l = m._home_apply(geo_st)
xr_written = json.load(open(f"{m.XRAY_DIR}/config.json"))
sb_written = json.load(open(f"{m.SB_DIR}/config.json"))
chk(ok and not any("geosite:" in e for r in xr_written["routing"]["rules"]
                   for e in r.get("domain", []))
    and any(r.get("rule_set") for r in sb_written["route"]["rules"]),
    "geo：apply 时 xray 校验不过自动降级、sing-box geo 规则照常写入")
m.core_check, m._home_ensure_dat = old_check, old_ensure
m._home_apply(None, old_st=m._home_load())

# 添加规则子菜单：1 域名/IP 批量 / 2 geosite 校验忽略写错 / 3 geoip / 0 返回
json.dump(SB0, open(f"{m.SB_DIR}/config.json", "w"))
json.dump(XR0, open(f"{m.XRAY_DIR}/config.json", "w"))
open(m.NODE_FILE, "w").write("vless://" + "uuid" + "@" + "node.example:443#🇺🇸USA·reality-vision\n" + TAIL)
m._home_apply(st(split=False, rules=["netflix.com"]))
old_geo_check = m._home_geo_check
m._home_geo_check = lambda kind, cat: {"openai": True, "anthropic": True,
                                       "us": True}.get(cat, False)
def drive_rules(answers):
    queue = list(answers)
    old_ask = m._ask
    m._ask = lambda prompt="": queue.pop(0)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            m._home_rules_menu(m._home_load())
    finally:
        m._ask = old_ask
    chk(not queue, f"规则菜单输入全部消费 {answers}")
    return buf.getvalue()
out = drive_rules(["1", "2", "openai,claude,notexist-xyz", "0",
                   "1", "3", "us,us", "0",
                   "1", "1", "example.org,bad domain!,netflix.com", "0", "0"])
chk("1. 域名/IP" in out and "2. geosite" in out and "3. geoip" in out and "0. 返回" in out,
    "添加规则子菜单：1域名/IP 2geosite 3geoip 0返回")
chk(m._home_load()["rules"] == ["netflix.com", "geosite:openai", "geosite:anthropic",
                                "geoip:us", "example.org"],
    "添加规则：批量添加、claude→anthropic、重复跳过")
chk("geosite:notexist-xyz 不存在" in out and "已忽略" in out
    and "claude 对应 anthropic 类别" in out,
    "添加规则：写错类别提示并忽略、别名有说明")
# 逐个删除 geo 规则
out = drive_rules(["2", "2", "0"])
chk(m._home_load()["rules"] == ["netflix.com", "geosite:anthropic", "geoip:us", "example.org"],
    "删除规则：geo 规则可逐个删")
m._home_geo_check = old_geo_check
m._home_apply(None, old_st=m._home_load())

# ── 规则集刷新：手动按钮立即拉最新 / 每天自动 / 失败保留旧的 ─────────────────────
json.dump(SB0, open(f"{m.SB_DIR}/config.json", "w"))
json.dump(XR0, open(f"{m.XRAY_DIR}/config.json", "w"))
open(m.NODE_FILE, "w").write("vless://" + "uuid" + "@" + "node.example:443#🇺🇸USA·reality-vision\n" + TAIL)
m._home_ensure_dat = lambda kinds: True
m._home_apply(st(split=True, rules=["geosite:openai", "geoip:us"]))
m._home_ensure_dat = old_ensure
open(f"{m.SB_DIR}/cache.db", "wb").write(b"old-cache")
sh_calls = []
old_sh, old_sleep = m.sh, m.time.sleep
m.time.sleep = lambda s: None
m.sh = lambda cmd, check=True: (sh_calls.append(cmd),
                                "active" if "is-active" in cmd else "")[1]
dl_calls.clear(); m._dl_gh = fake_dl
m._home_geo_check = lambda kind, cat: True
chk(m._home_geo_refresh(m._home_load(), manual=True) is True
    and len(dl_calls) == 2 and "systemctl restart xray" in sh_calls
    and "systemctl restart sing-box" in sh_calls
    and not os.path.exists(f"{m.SB_DIR}/cache.db.bak"),
    "刷新规则集（手动）：dat 拉最新+重启 xray、清 sb 缓存重拉")
# 类别已不存在 / 网络校验不了：整批不刷、保留旧的
open(f"{m.SB_DIR}/cache.db", "wb").write(b"old-cache")
dl_calls.clear(); sh_calls.clear()
m._home_geo_check = lambda kind, cat: False
chk(m._home_geo_refresh(m._home_load(), manual=True) is False
    and not dl_calls and not sh_calls
    and open(f"{m.SB_DIR}/cache.db", "rb").read() == b"old-cache",
    "刷新规则集：类别不存在整批不刷、保留旧规则集")
m._home_geo_check = lambda kind, cat: None
chk(m._home_geo_refresh(m._home_load(), manual=True) is False and not dl_calls,
    "刷新规则集：网络校验不了保留旧的")
# sb 重拉失败：还原旧缓存
m._home_geo_check = lambda kind, cat: True
m.sh = lambda cmd, check=True: (sh_calls.append(cmd),
                                "inactive" if "is-active" in cmd else "")[1]
chk(m._home_geo_refresh(m._home_load(), manual=True) is False
    and open(f"{m.SB_DIR}/cache.db", "rb").read() == b"old-cache",
    "刷新规则集：sing-box 重拉失败还原旧缓存")
# 每日自动：只刷 dat，不清 sb 缓存不重启 sb
dl_calls.clear(); sh_calls.clear()
m.sh = lambda cmd, check=True: (sh_calls.append(cmd),
                                "active" if "is-active" in cmd else "")[1]
m._home_geo_daily()
chk(len(dl_calls) == 2 and "systemctl restart sing-box" not in sh_calls
    and open(f"{m.SB_DIR}/cache.db", "rb").read() == b"old-cache",
    "刷新规则集（每天自动）：只刷 xray dat，sing-box 靠 24h 自更新不重启")
# 菜单按钮：分流规则界面 4 刷新规则集
refresh_calls = []
old_refresh = m._home_geo_refresh
m._home_geo_refresh = lambda st_, manual=True: refresh_calls.append(manual) or True
out = drive_rules(["4", "0"])
chk("4. 刷新规则集" in out and refresh_calls == [True],
    "分流规则界面有「4 刷新规则集」手动按钮")
m._home_geo_refresh = old_refresh
m._home_geo_check = old_geo_check
m._dl_gh = old_dl; m.sh = old_sh; m.time.sleep = old_sleep
m._home_apply(None, old_st=m._home_load())

print()
if fails:
    print(f"✖ {len(fails)} 项失败"); sys.exit(1)
print("✔ 全部通过")
