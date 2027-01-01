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

def st(**kw):
    d = {"server": "home.example", "port": 1080, "username": "u1", "password": "s3cret-pw",
         "name": "家宽", "split": False, "udp": False, "rules": ["netflix.com"],
         "presets": [], "core": "sb", "in_port": 23456, "in_password": "in-pw-123",
         "method": "aes-256-gcm", "link": ""}
    d.update(kw)
    return d

SB0 = {"inbounds": [{"type": "hysteria2", "tag": "🇺🇸USA·hy2", "listen": "::", "listen_port": 443}],
       "outbounds": [{"type": "direct", "tag": "direct"}]}
XR0 = {"inbounds": [{"tag": "🇺🇸USA·trojan²", "listen": "::", "port": 8443, "protocol": "trojan",
                     "settings": {"clients": [{"password": "x"}]}}],
       "outbounds": [{"protocol": "freedom", "tag": "direct"},
                     {"protocol": "blackhole", "tag": "block"}]}

# ── 开关关（默认）：按入站，家宽入站全走 SOCKS5、其他核不动 ────────────────────
s = st()
sb = m._home_sb_cfg(SB0, s, True)
chk(any(ib["tag"] == m.HOME_IN_TAG and ib["type"] == "shadowsocks"
        and ib["network"] == "tcp" for ib in sb["inbounds"]), "关：sb 家宽入站 ss/TCP only")
chk(any(ob["tag"] == m.HOME_OUT_TAG and ob["type"] == "socks"
        and ob["server"] == "home.example" and ob["network"] == "tcp"
        for ob in sb["outbounds"]), "关：sb socks 出站（UDP 关→tcp）")
chk(sb["route"]["rules"] == [{"inbound": [m.HOME_IN_TAG], "outbound": m.HOME_OUT_TAG}],
    "关：sb 只有入站规则")
chk(m._home_xr_cfg(XR0, s, False) is None, "关：非家宽核 xray 配置逐字节不变")
chk(m._home_decide(s, m.HOME_IN_TAG, "example.com") == "home", "关：家宽入站→home")
chk(m._home_decide(s, "other", "netflix.com") == "direct", "关：其他入站→direct（规则不生效）")
chk(m._home_decide(s, m.HOME_IN_TAG, "example.com", network="udp") == "reject",
    "关：UDP 关时家宽入站 UDP 拒绝、不直出")

# ── 开关开：按目标域名，两核都注入；家宽入站也按规则 ───────────────────────────
s2 = st(split=True, presets=["ai"])
sb2 = m._home_sb_cfg(SB0, s2, True)
xr2 = m._home_xr_cfg(XR0, s2, False)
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
chk(m._home_decide(s2, m.HOME_IN_TAG, "example.com") == "direct", "开：家宽入站未命中→direct")
chk(m._home_decide(s2, "other", "www.netflix.com", network="udp") == "reject",
    "开：命中 UDP 关→reject 不直出")
s3 = st(split=True, udp=True, rules=["9.0.0.0/24"])
chk(m._home_decide(s3, "other", "", "9.0.0.9", "udp") == "home", "开+UDP开：IP段命中 UDP→home")
sb3 = m._home_sb_cfg(SB0, s3, True)
chk(any(r.get("ip_cidr") == ["9.0.0.0/24"] for r in sb3["route"]["rules"]), "IP 段规则进 sb")
chk(not any(r.get("action") == "reject" for r in sb3["route"]["rules"]), "UDP 开：无拒绝规则")
chk(any(ib["network"] == "tcp,udp" for ib in sb3["inbounds"] if ib["tag"] == m.HOME_IN_TAG),
    "UDP 开：入站 tcp,udp")

# ── 幂等 / 删除清理 / 无落地机不变 ─────────────────────────────────────────────
chk(m._home_sb_cfg(sb2, s2, True) is None, "幂等：重复 apply sb 不变")
chk(m._home_xr_cfg(xr2, s2, False) is None, "幂等：重复 apply xray 不变")
back = m._home_sb_cfg(sb2, None, False)
chk(json.dumps(back, sort_keys=True) == json.dumps(SB0, sort_keys=True),
    "删除：sb 配置回到原样（含 sniff 清理）")
backx = m._home_xr_cfg(xr2, None, False)
chk(json.dumps(backx, sort_keys=True) == json.dumps(XR0, sort_keys=True),
    "删除：xray 配置回到原样（含 sniffing 清理）")
chk(m._home_sb_cfg(SB0, None, False) is None and m._home_xr_cfg(XR0, None, False) is None,
    "无落地机：两核配置逐字节不变")
# BT 规则在前、家宽在后
json.dump({"enabled": True}, open(m.BT_STATE, "w"))
sb_bt = dict(SB0, route={"rules": [{"action": "sniff"},
                                   {"protocol": ["bittorrent"], "action": "reject"}]})
r = m._home_sb_cfg(sb_bt, s2, True)["route"]["rules"]
chk(r[1].get("protocol") == ["bittorrent"] and r[2].get("network") == "udp",
    "优先级：BT 拒绝在前、家宽规则在后")
os.remove(m.BT_STATE)

# ── 链接 / 三格式 / 凭据不外泄 ─────────────────────────────────────────────────
link = m._home_link(st(name="我家宽带"))
chk(link.startswith("ss://") and "s3cret-pw" not in link and "home.example" not in link,
    "链接只含入站参数、无落地机凭据/地址")
ylines, nodes = m.parse_nodes([link])
chk(len(nodes) == 1 and 'type: "ss"' in ylines[0] and nodes[0][1]["type"] == "ss"
    and "我家宽带" in nodes[0][1]["name"] and "🇺🇸USA" in nodes[0][1]["name"],
    "自定义名+机器前缀进节点池")
d = nodes[0][1]
ob = m.mihomo_to_sb_outbound("ss", d)
chk(ob and ob["type"] == "shadowsocks" and ob["method"] == "aes-256-gcm"
    and "s3cret-pw" not in json.dumps(ob), "sing-box 订阅出站生成、无落地凭据")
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
ok, errs, lk = m._home_apply(s4)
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
ok, errs, lk5 = m._home_apply(s5)
chk(ok and lk5 in m.read_saved_links(), "老状态无 in_sub：默认加入配置")
m._write_links_file(m.read_saved_links())
chk(lk5 in open(m.LINKS_FILE).read(), "聚合 .links 含家宽 ss 链接")
# 改名：新名进链接段、旧名清掉、尾部保留
s5["name"] = "新家宽"
ok, errs, lk5b = m._home_apply(s5)
chk(lk5b in m.read_saved_links() and lk5 not in open(m.NODE_FILE).read()
    and open(m.NODE_FILE).read().endswith(TAIL), "带 # 尾部改名：新链接进段、旧的清掉")
# 关加入配置：链接出订阅/.links，核心入站/出站保留
s5["in_sub"] = False
ok, errs, lk5c = m._home_apply(s5)
chk(ok and lk5c == "" and lk5b not in m.read_saved_links(), "加入配置关：链接出 read_saved_links")
m._write_links_file(m.read_saved_links())
chk(lk5b not in open(m.LINKS_FILE).read(), "加入配置关：.links 也没有家宽链接")
sbcfg = json.load(open(f"{m.SB_DIR}/config.json"))
chk(any(ib["tag"] == m.HOME_IN_TAG for ib in sbcfg["inbounds"])
    and any(ob["tag"] == m.HOME_OUT_TAG for ob in sbcfg["outbounds"]),
    "加入配置关：核心入站/出站照常保留")
chk(m.home_reapply() == "", "加入配置关：home_reapply 返回空、不并进安装链接")
# 分流开 + 加入配置关：规则照常注入（流量仍按规则走家宽）
s5["split"] = True
ok, errs, _ = m._home_apply(s5)
sbcfg = json.load(open(f"{m.SB_DIR}/config.json"))
chk(any(r.get("outbound") == m.HOME_OUT_TAG for r in sbcfg["route"]["rules"]),
    "分流开+加入配置关：分流规则照常生效")
s5["split"] = False
m._home_apply(s5)
# 重新打开：链接回来
s5["in_sub"] = True
ok, errs, lk5d = m._home_apply(s5)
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

# ── 解析/规范化 ────────────────────────────────────────────────────────────────
p = m._home_parse_link("socks5://user:p%40ss" + "@" + "home.example:1080")
chk(p == {"server": "home.example", "port": 1080, "username": "user", "password": "p@ss"},
    "粘贴 socks5:// 链接解析（含转义密码）")
chk(m._home_parse_link("user:pass" + "@" + "home.example:1080")["port"] == 1080, "无 scheme 也能解析")
chk(m._home_parse_link("https://node.example") is None, "非 socks 链接拒绝")
chk(m._home_norm_rule("*.Netflix.COM.") == "netflix.com", "规则规范化 *.+大小写")
chk(m._home_norm_rule("9.0.0.9/24") == "9.0.0.0/24", "IP 段规范化")
chk(m._home_norm_rule("not a domain") is None and m._home_norm_rule("") is None, "坏规则拒绝")
chk(m._home_clean_name("a·b#c") == "a b c" and m._home_clean_name("") == "家宽", "节点名清洗/默认")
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
sim = st(server="127.0.0.1", port=sport)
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
chk(m._home_udp_test(st(server="127.0.0.1", port=holder2[0])) is False,
    "模拟：商家不支持 UDP 时如实报不通")
try:
    m._socks5_connect("127.0.0.1", 1, "u1", "x", "example.com", 80, 3)
    chk(False, "模拟：落地机不可达应报错")
except Exception as e:
    chk(isinstance(e, ConnectionRefusedError), "模拟：不可达明确报错")

print()
if fails:
    print(f"✖ {len(fails)} 项失败"); sys.exit(1)
print("✔ 全部通过")
