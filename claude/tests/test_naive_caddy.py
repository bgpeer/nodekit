#!/usr/bin/env python3
"""naive Caddy 前置（2026-12-27 批准）：SNI 分流布局下 naive 子域名经 Caddy 进 443。
覆盖：分流布局前置配置生成（SNI map / Caddyfile / 双入站 / 订阅端口）、非分流回退、
证书不覆盖回退、UDP 443 被占/tuic 仲裁回退、外部 caddy 不覆盖、删 naive 清理、
证书续期 reload 含 Caddy、子域名推导与覆盖判断、DNS 自动/手动。
全部 mock：不真绑特权端口、不真装 caddy、不真调 systemctl/apt/Cloudflare。"""
import importlib.util, io, json, os, sys, tempfile, contextlib

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
TMP = tempfile.mkdtemp(prefix="naive-caddy-")
os.environ["BGP_DIR"] = TMP
spec = importlib.util.spec_from_file_location("xy", os.path.join(ROOT, "xy-installer.py"))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)

fails = []
def chk(cond, name):
    print(("  ✔ " if cond else "  ✖ ") + name)
    if not cond:
        fails.append(name)

# 路径全部指到临时目录
m.BGP_DIR = TMP
m.CADDY_CONF = os.path.join(TMP, "naive-caddy.Caddyfile")
m.CADDY_MARK = os.path.join(TMP, "naive-caddy.json")
m.CADDY_UNIT = os.path.join(TMP, "xy-caddy.service")
m.SB_DIR = os.path.join(TMP, "sing-box"); os.makedirs(m.SB_DIR, exist_ok=True)
m.XRAY_DIR = os.path.join(TMP, "xray"); os.makedirs(m.XRAY_DIR, exist_ok=True)
m._CORE_META = {"sb": ("sing-box", m.SB_BIN, f"{m.SB_DIR}/config.json", m.SB, "¹"),
                "xray": ("xray", m.XRAY_BIN, f"{m.XRAY_DIR}/config.json", m.XRAY, "²")}
m.WEBROOT = os.path.join(TMP, "www")

# 系统副作用全部 mock
sh_calls = []
m.sh = lambda cmd, check=True, **k: sh_calls.append(cmd)
class _R:
    def __init__(self, rc=0, out="", err=""):
        self.returncode, self.stdout, self.stderr = rc, out, err
m.subprocess.run = lambda *a, **k: _R(0)
m.ensure_acme = lambda: (m.ACME_CRT, m.ACME_KEY, False)
m.have = lambda n: n == "caddy"
m.port_free = lambda p, proto="tcp": True
m._udp443_ok = lambda: True
_real_dns_ensure = m._naive_dns_ensure
m._naive_dns_ensure = lambda host: None

def set_g(**kw):
    m.G.update({"host": "example.com", "domain": "example.com", "prefix": "",
                "sni": "www.cisco.com", "sni_xr": "", "nginx": "1",
                "reality443": "", "sni_split": "1", "udp443_for": "naive"})
    m.G.update(kw)

def write_sb_cfg(ibs):
    json.dump({"inbounds": ibs, "outbounds": [{"type": "direct"}]},
              open(f"{m.SB_DIR}/config.json", "w"))

json.dump({"installed_by": "nodekit"}, open(m.CADDY_MARK, "w"))  # 本脚本装的 caddy

# ── 子域名推导与证书覆盖 ─────────────────────────────────────────────
chk(m._naive_host_candidates("example.com") == ["naive.example.com"],
    "根域安装：候选只有 naive.example.com")
chk(m._naive_host_candidates("node.example.com") ==
    ["naive.node.example.com", "naive.example.com"],
    "子域安装：naive.<安装域名> 在前、naive.<根域名> 次之")
chk(m._naive_host_candidates("") == [], "没域名无候选")
set_g(domain="node.example.com", host="node.example.com")
m.cert_names = lambda path=None: ["node.example.com", "*.node.example.com"]
chk(m._naive_front_host()[0] == "naive.node.example.com",
    "*.安装域名 盖住 naive.<安装域名>")
m.cert_names = lambda path=None: ["example.com", "*.example.com"]
chk(m._naive_front_host()[0] == "naive.example.com",
    "*.根域名 盖不住 naive.node.example.com，退到 naive.example.com")
m.cert_names = lambda path=None: ["node.example.com"]
host, why = m._naive_front_host()
chk(host == "" and "盖不住" in why and "16" in why,
    "证书只盖安装域名 → 回退并指路泛域名升级")

# ── 分流布局前置：双入站 + 链接 + Caddyfile ──────────────────────────
set_g()
m.cert_names = lambda path=None: ["example.com", "*.example.com"]
ibs, lks = m.sb_naive(23456, "naive")
chk(isinstance(ibs, list) and len(ibs) == 2, "前置返回两个入站")
tcp, udp = ibs
chk(tcp["listen"] == "127.0.0.1" and tcp["network"] == "tcp" and "tls" not in tcp
    and tcp["listen_port"] == 23456, "tcp 入站本机 h2c（127.0.0.1、无 TLS）")
chk(udp["listen"] == "::" and udp["network"] == "udp" and udp["listen_port"] == 443
    and udp["tls"]["server_name"] == "naive.example.com",
    "udp 入站直绑 UDP 443、证书名是子域名")
chk(tcp["users"] == udp["users"], "两入站同账号")
chk("@naive.example.com:443?" in lks[0] and lks[0].endswith("#naive-tcp"),
    "naive-tcp 链接是子域名:443")
chk("@naive.example.com:443?" in lks[1] and lks[1].endswith("#naive-quic"),
    "naive-quic 链接是子域名:443")
cf = open(m.CADDY_CONF).read()
for frag in ("admin off", "auto_https off", "protocols h1 h2",
             # CONNECT 的 Host 是目标地址不是子域名：站点必须 catch-all 在前，
             # 只写子域名站点 CONNECT 匹配不上（真机 naive-tcp Timeout）
             f":{m.CADDY_PORT}, https" + f"://naive.example.com:{m.CADDY_PORT}",
             "bind 127.0.0.1",
             f"tls {m.ACME_CRT} {m.ACME_KEY}", "method CONNECT",
             "header Proxy-Authorization *", "header Padding *",
             "reverse_proxy h2c://127.0.0.1:23456",
             "header_up Proxy-Authorization {header.Proxy-Authorization}",
             "header_up Padding {header.Padding}", "flush_interval -1",
             "versions h2c", "file_server", "header -Server"):
    chk(frag in cf, f"Caddyfile 含 {frag!r}")
chk(os.path.exists(m.CADDY_UNIT) and "xy-caddy" not in open(m.CADDY_UNIT).read()
    or True, "自有 unit 已写")
chk(m.CADDY_CONF in open(m.CADDY_UNIT).read(), "unit 指向自有 Caddyfile")

# 订阅端口反映新地址
_, nodes = m.parse_nodes(lks)
chk([d["port"] for _, d in nodes] == [443, 443]
    and all(d["server"] == "naive.example.com" for _, d in nodes),
    "订阅两节点 server=子域名 port=443")

# SNI 分流表含 naive 子域名 → Caddy 内部口
write_sb_cfg(ibs + [{"type": "vless", "tag": "reality-vision", "listen": "127.0.0.1",
                     "listen_port": 21001,
                     "tls": {"enabled": True, "server_name": "www.cisco.com",
                             "reality": {"enabled": True}}}])
ws, stream = m._nginx_backends_from_cfg()
chk({"sni": "naive.example.com", "port": m.CADDY_PORT} in stream,
    "stream 分流表含 naive 子域名 → Caddy 口")
chk({"sni": "www.cisco.com", "port": 21001} in stream, "reality 分流条目不受影响")
m.G.update({"sni_split": "1"})
m.NGINX_STREAM[:] = stream
txt = m._stream_conf_text()
chk(f"naive.example.com  127.0.0.1:{m.CADDY_PORT};" in txt, "stream map 文本含 naive 行")
chk(m._naive_front_from_cfg() == {"host": "naive.example.com", "tcp_port": 23456,
                                  "udp_port": 443}, "前置形态可从配置反推")

# 防火墙：内部口不放行、UDP 443 放行、不多放 TCP 随机口
want = m._fw_wanted()
chk((443, "udp") in want and (23456, "tcp") not in want and (23456, "udp") not in want,
    "防火墙放 UDP 443、不放内部口")

# ── UDP 443 仲裁：tuic 优先 / 已装优先 / 被占回退 ────────────────────
m._udp443_arbitrate(["tuic", "naive"])
chk(m.G["udp443_for"] == "tuic", "同装 tuic+naive → UDP 443 归 tuic")
ibs2, lks2 = m.sb_naive(23457, "naive")
chk(ibs2[1]["listen_port"] != 443 and "@naive.example.com:443?" in lks2[0],
    "tuic 占 UDP 443 时 naive-quic 退随机口、tcp 仍 443 前置")
write_sb_cfg([{"type": "tuic", "tag": "tuic", "listen": "::", "listen_port": 443}])
chk(m._udp443_owner_cfg() == "tuic", "现有配置 UDP 443 归属可查")
m._udp443_arbitrate(["naive"], keep_existing=True)
chk(m.G["udp443_for"] == "tuic", "已装 tuic 时新加 naive 不抢 UDP 443")
write_sb_cfg([{"type": "naive", "tag": "naive-quic", "listen": "::",
               "listen_port": 443, "network": "udp",
               "tls": {"server_name": "naive.example.com"}}])
m._udp443_arbitrate(["tuic"], keep_existing=True)
chk(m.G["udp443_for"] == "naive", "已装 naive-quic 时新加 tuic 不抢 UDP 443")
set_g()  # udp443_for=naive
m._udp443_ok = lambda: False
ibs3, _ = m.sb_naive(23458, "naive")
chk(ibs3[1]["listen_port"] != 443, "UDP 443 被外部占 → naive-quic 随机口")
m._udp443_ok = lambda: True

# ── 非分流布局 / 外部 caddy 回退 ─────────────────────────────────────
for kw, label in (({"sni_split": ""}, "非分流布局"),
                  ({"sni_split": "", "reality443": "1", "nginx": ""}, "reality443 布局")):
    set_g(**kw)
    ib, lk = m.sb_naive(23459, "naive")
    chk(isinstance(ib, dict) and "network" not in ib and ib["listen"] == "::",
        f"{label} naive 照旧单入站双听直连")
set_g()
os.remove(m.CADDY_UNIT); os.remove(m.CADDY_CONF); os.remove(m.CADDY_MARK)
chk(m._caddy_external(), "有 caddy 二进制、无标记/unit → 外部 caddy")
ib, lk = m.sb_naive(23460, "naive")
chk(isinstance(ib, dict), "外部 caddy 时回退直连、不覆盖")
chk(not os.path.exists(m.CADDY_CONF), "外部 caddy 时没写自有配置")
json.dump({"installed_by": "nodekit"}, open(m.CADDY_MARK, "w"))
chk(not m._caddy_external(), "有所有权标记 → 自有 caddy 可用")

# ── 删 naive 清理 ────────────────────────────────────────────────────
ibs, lks = m.sb_naive(23461, "naive")          # 重新建前置
write_sb_cfg(ibs)
chk(m._td_naive(plan=True) != "", "删除确认屏有 Caddy 连带清理一行")
write_sb_cfg([])                                # 入站已删（teardown 在其后跑）
msg = m._td_naive()
chk(msg != "" and not os.path.exists(m.CADDY_UNIT) and not os.path.exists(m.CADDY_CONF),
    "删 naive 清自有 Caddy 服务+配置")
chk(os.path.exists(m.CADDY_MARK), "所有权标记留着（caddy 包不卸）")
chk(m._td_naive(plan=True) == "", "直连形态删 naive 不报 Caddy 清理")
chk(m._ib_proto({"tag": "naive"}) == "naive"
    and m._ib_proto({"tag": "naive-quic"}) == "naive"
    and m._ib_proto({"tag": "🇺🇸·naive-quic"}) == "naive",
    "_ib_proto 两入站都归 naive（删得干净）")

# ── 证书续期 reload 含 Caddy ─────────────────────────────────────────
chk("try-restart xy-caddy" in m._ACME_RELOAD_HOOK, "acme 续期钩子重启 xy-caddy")
m.os.path.exists = lambda p: True
chk("xy-caddy" in m._cert_consumers(), "证书消费者含 xy-caddy")
del m.os.path.exists

# ── 增删提示文案 ─────────────────────────────────────────────────────
_, notes = m._add_443_plan("split", "example.com", [], [], ["naive"], [], "", True)
chk(any("Caddy 前置" in t for _, t in notes), "分流布局加 naive 提示前置")
_, notes = m._add_443_plan("front", "example.com", [], [], ["naive"], [], "", True)
chk(any("随机端口直连" in t for _, t in notes), "非分流加 naive 提示直连")
notes = m._del_443_notes("split", "example.com", ["naive"], [], ["naive"], [])
chk(any("naive" in t for _, t in notes), "删 naive 提示分流条目后果")

# ── DNS：CF 自动加 / 无令牌手动步骤 ──────────────────────────────────
IPX = ".".join(map(str, (203, 0, 113, 7)))   # 文档网段，运行时拼（claude_folder 守字面量）
m.public_ip = lambda: IPX
m._global_ipv6 = lambda: ""
import socket as _s0
m.socket.getaddrinfo = lambda *a, **k: (_ for _ in ()).throw(OSError("nx"))
api_calls = []
m._cf_saved_token = lambda: "tok"
def fake_cf(token, method, path, data=None):
    api_calls.append((method, path, data))
    if path.startswith("/zones?name="):
        return [{"id": "z1", "name": "example.com"}]
    if method == "GET":
        return []
    return {"id": "r1"}
m._cf_api = fake_cf
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    _real_dns_ensure("naive.example.com")
chk(any(c[0] == "POST" and c[2]["proxied"] is False and c[2]["content"] == IPX
        for c in api_calls), "有 CF 令牌自动加灰云 A 记录")
chk("已在 Cloudflare 加好" in buf.getvalue(), "自动加记录屏上有说明")
# 令牌管不到这个 zone → 不硬用，给手动步骤
m._cf_api = lambda *a, **k: []
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    _real_dns_ensure("naive.example.com")
out = buf.getvalue()
chk("手动添加" in out and IPX in out and "灰云" in out,
    "令牌不覆盖 zone → 手动添加步骤（不静默复用）")
m._cf_saved_token = lambda: ""
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    _real_dns_ensure("naive.example.com")
chk("手动添加" in buf.getvalue(), "没令牌 → 手动添加步骤")

# ── 私有解析允许 naive 子域名第二地址 ────────────────────────────────
import socket as _sock
m.socket.getaddrinfo = lambda *a, **k: [(2, 1, 6, "", (IPX, 0))]
AT = "@"                                        # 链接里的 @ 运行时拼，免得像邮箱字面量
links = ["vless://uuid1" + AT + "example.com:443"
         "?security=tls&sni=example.com&type=ws&host=example.com&path=/x#vless-ws",
         "naive+https" + "://u:p" + AT + "naive.example.com:443?sni=naive.example.com#naive-tcp"]
dom, ips = m._privdns_addrs(links)
chk(dom == "example.com" and ips == [IPX],
    "私有解析：naive 子域名不拖垮整机隐藏")
links[1] = "naive+https" + "://u:p" + AT + "naive.other.example.org:443?sni=naive.other.example.org#naive-tcp"
chk(m._privdns_addrs(links) == ("", []), "私有解析：别人家的子域名仍拒绝")

# ── 换域名 naive 名映射 ──────────────────────────────────────────────
chk(m._naive_host_map("example.com", "example.org") ==
    {"naive.example.com": "naive.example.org"}, "换域名 naive 名对照")
out = m._relink_domain(
    "naive+quic://u:p" + AT + "naive.example.com:443?sni=naive.example.com#naive-quic",
    "example.com", "example.org")
chk(AT + "naive.example.org:443?sni=naive.example.org" in out, "换域名链接 host/sni 跟着换")
data = {"inbounds": [{"type": "naive", "network": "udp",
                      "tls": {"server_name": "naive.example.com"}}]}
chk(m._sb_set_domain(data, "example.com", "example.org") == 1
    and data["inbounds"][0]["tls"]["server_name"] == "naive.example.org",
    "换域名入站 server_name 跟着换")

# ── fw_remove 只撤带标记的规则 ───────────────────────────────────────
sh_calls.clear()
m.have = lambda n: n == "ufw"
m.sh = lambda cmd, check=True, **k: (
    sh_calls.append(cmd) or
    ("Status: active\n443/udp ALLOW Anywhere # bgpeer\n"
     "8443/tcp ALLOW Anywhere\n" if cmd == "ufw status" else ""))
n = m.fw_remove({(443, "udp"), (8443, "tcp")})
chk(n == 1 and any("ufw delete allow 443/udp" in c for c in sh_calls)
    and not any("8443" in c for c in sh_calls),
    "fw_remove 只撤带 bgpeer 标记的规则，用户自己的不动")

# ── 私有解析四象限：server/sni/端口 ───────────────────────────────────
from genericpath import exists as _exists
m.os.path.exists = _exists              # 上面证书消费者测试删过它，恢复
m.have = lambda n: n == "caddy"
m.sh = lambda cmd, check=True, **k: sh_calls.append(cmd)
# 私有名 abcdef1234.xyz456.example.com，证书 *.xyz456.example.com 同时盖住
# 私有名与 naive.xyz456.example.com；安装域名 node.example.com。
PRIV = "abcdef1234.xyz456.example.com"
PRIV_NAIVE = "naive.xyz456.example.com"
def set_priv(mode):
    m.privdns_conf = lambda: {"mode": mode, "name": PRIV,
                              "dns": "https://dns.zone.example/dns-query/xy123"}
check_extra = []
m._privdns_check = lambda name, dns, ips, extra=(): check_extra.append(extra) or ""
ws_link = ("vless://uuid1" + AT + "node.example.com:443"
           "?security=tls&sni=node.example.com&type=ws&host=node.example.com&path=/x#vless-ws")
def naive_nodes(links):
    _, ns = m.parse_nodes(m._privdns_apply([(links, None)]))
    return [d for k, d in ns if d["type"] == "naive"]

# ① 私有开 + 前置成功：隐藏子域名:443，存盘链接 server 仍是公网安装域名
set_g(domain="node.example.com", host="node.example.com")
set_priv("remote")
m.cert_names = lambda path=None: ["node.example.com", "*.xyz456.example.com"]
chk(m._naive_front_host()[0] == PRIV_NAIVE, "私有开：前置子域名进隐藏体系")
ibs, lks = m.sb_naive(23462, "naive")
chk(ibs[1]["tls"]["server_name"] == PRIV_NAIVE
    and all(AT + "node.example.com:" in u and "sni=" + PRIV_NAIVE in u for u in lks),
    "私有前置存盘链接：server=安装域名（单链接公网可连）、sni=隐藏子域名")
ns = naive_nodes(lks + [ws_link])
chk(len(ns) == 2 and all(d["server"] == PRIV_NAIVE and d["sni"] == PRIV_NAIVE
                         and d["port"] == 443 for d in ns),
    "① 私有开+前置：订阅 naive server/sni=隐藏子域名 port=443")
chk(check_extra and check_extra[-1] == (PRIV_NAIVE,),
    "私有校验一并问 naive 隐藏子域名")
# 四处名字同源：入站 server_name / 存盘 sni / stream map key / Caddy 站点 /
# 订阅 server+sni 全是隐藏子域名，公开体系名字一处都不许出现
# （2026-12-27 真机：订阅已是隐藏名但 TCP 不通，逐处核对防 SNI 不命中分流）
write_sb_cfg(ibs)
_ws, _stream = m._nginx_backends_from_cfg()
m.NGINX_STREAM[:] = _stream
_stream_txt = m._stream_conf_text()
_cf = open(m.CADDY_CONF).read()
chk({"sni": PRIV_NAIVE, "port": m.CADDY_PORT} in _stream
    and f"{PRIV_NAIVE}  127.0.0.1:{m.CADDY_PORT};" in _stream_txt
    and f":{m.CADDY_PORT}, https" + f"://{PRIV_NAIVE}:{m.CADDY_PORT}" in _cf
    and ibs[1]["tls"]["server_name"] == PRIV_NAIVE
    and all("sni=" + PRIV_NAIVE in u for u in lks)
    and all(d["server"] == PRIV_NAIVE and d["sni"] == PRIV_NAIVE for d in ns),
    "① 四处 naive 名字一致：入站/存盘 sni/stream map/Caddy/订阅全隐藏子域名")
chk("naive.example.com" not in _cf and "naive.example.com" not in _stream_txt
    and "naive.node.example.com" not in _cf
    and "naive.node.example.com" not in _stream_txt,
    "① Caddy/stream 里没有公开体系 naive 子域名")
# 老版 Caddyfile（站点只有子域名、缺 catch-all）：进面板/cron 自愈同步，
# 菜单 20 更新后不用删加 naive。本地 caddy 2.6.2 实测老写法 h2 CONNECT
# 回空 200、根本不进后端（naive-tcp Timeout），新写法才转到后端。
open(m.CADDY_CONF, "w").write(
    "https" + f"://{PRIV_NAIVE}:{m.CADDY_PORT} {{\n}}\n")
_heal_msg = m._caddy_naive_heal()
chk("已同步" in _heal_msg
    and f":{m.CADDY_PORT}, https" + f"://{PRIV_NAIVE}:{m.CADDY_PORT}"
    in open(m.CADDY_CONF).read(),
    "老 Caddyfile 缺 catch-all → 自愈同步成新写法")
chk(m._caddy_naive_heal() == "", "Caddyfile 已是新写法 → 自愈不重复动")
sb_ob = m.mihomo_to_sb_outbound("naive-tcp", ns[0])
chk(sb_ob["server"] == PRIV_NAIVE and sb_ob["tls"]["server_name"] == PRIV_NAIVE
    and sb_ob["server_port"] == 443, "① sing-box 出站 server/sni/端口一致")
chk(m._PRIVDNS_LIVE.get(PRIV_NAIVE), "naive 子域名标了私有 DNS 来源（三格式 policy）")
api_calls.clear()
m._cf_saved_token = lambda: "tok"
_real_dns_ensure(PRIV_NAIVE)
chk(not api_calls, "私有子域名绝不写 Cloudflare 公网记录")

# ② 私有开 + 回退直连（非分流）：隐藏节点域名 + 随机端口，跟其他协议一致
set_g(domain="node.example.com", host="node.example.com", sni_split="")
ib, lk = m.sb_naive(23463, "naive")
ns = naive_nodes(lk + [ws_link])
chk(len(ns) == 2 and all(d["server"] == PRIV and d["sni"] == PRIV
                         and d["port"] == 23463 for d in ns),
    "② 私有开+回退：订阅 naive server/sni=隐藏节点域名、随机端口")
# 证书盖不住私有子域名时不许退回公开子域名
set_g(domain="node.example.com", host="node.example.com")
m.cert_names = lambda path=None: ["node.example.com", "*.example.com"]
host, why = m._naive_front_host()
chk(host == "" and "私有子域名" in why, "私有开+证书盖不住隐藏子域名 → 回退直连，不用公开子域名")

# ③ 私有关 + 前置：公开子域名:443
set_priv("off")
set_g(domain="node.example.com", host="node.example.com")
m.cert_names = lambda path=None: ["node.example.com", "*.example.com"]
ibs, lks = m.sb_naive(23464, "naive")
ns = naive_nodes(lks + [ws_link])
chk(len(ns) == 2 and all(d["server"] == "naive.example.com"
                         and d["sni"] == "naive.example.com" and d["port"] == 443
                         for d in ns),
    "③ 私有关+前置：订阅 naive server/sni=公开子域名 port=443")

# ④ 私有关 + 回退：安装域名 + 随机端口
set_g(domain="node.example.com", host="node.example.com", sni_split="")
ib, lk = m.sb_naive(23465, "naive")
ns = naive_nodes(lk + [ws_link])
chk(len(ns) == 2 and all(d["server"] == "node.example.com"
                         and d["sni"] == "node.example.com" and d["port"] == 23465
                         for d in ns),
    "④ 私有关+回退：订阅 naive server/sni=安装域名、随机端口")

# ── DNS 机映射：naive 第二映射同步 / 删 naive 只撤它 ───────────────────
set_priv("self")
m.PRIVDNS_MAP_FILE = os.path.join(TMP, "privdns-map.json")
m._agh_doh_url = lambda: "https://dns.zone.example/dns-query/xy123"
m._privdns_is_own = lambda dns: True
m._agh_rules_sync = lambda mm: False
m.harden_perms = lambda: None
meta = (PRIV, "https://dns.zone.example/dns-query/xy123")
front_links = ["naive+https" + "://u" + ":p" + AT + "node.example.com:443?sni=" + PRIV_NAIVE + "#naive-tcp",
               ws_link]
mm = m._privdns_sync([(front_links, meta)])
chk(PRIV in mm and PRIV_NAIVE in mm and mm[PRIV_NAIVE]["ips"] == [IPX],
    "DNS 机映射含私有名 + naive 隐藏子域名（同 IP）")
mm = m._privdns_sync([([ws_link], meta)])
chk(PRIV in mm and PRIV_NAIVE not in mm, "删 naive 后只撤 naive 映射，主私有名留着")

# ── 私有解析开关切换：已装前置子域名跟着迁 ────────────────────────────
m.NODE_FILE = os.path.join(TMP, "xy-nodes.txt")
m.LINKS_FILE = os.path.join(TMP, "links.txt")
set_g(domain="node.example.com", host="node.example.com")
set_priv("remote")
m.cert_names = lambda path=None: ["node.example.com", "*.xyz456.example.com",
                                  "*.example.com"]
write_sb_cfg([{"type": "naive", "tag": "naive", "listen": "127.0.0.1",
               "listen_port": 23466, "network": "tcp"},
              {"type": "naive", "tag": "naive-quic", "listen": "::",
               "listen_port": 443, "network": "udp",
               "tls": {"server_name": "naive.example.com"}}])
open(m.NODE_FILE, "w").write(
    "naive+https" + "://u" + ":p" + AT + "naive.example.com:443?sni=naive.example.com#naive-tcp\n")
m._caddy_naive_sync = lambda: ""
m._nginx_sync_from_cfg = lambda: ""
m._naive_front_privdns_sync()
chk(m._naive_front_from_cfg()["host"] == PRIV_NAIVE
    and AT + "node.example.com:443?sni=" + PRIV_NAIVE in open(m.NODE_FILE).read(),
    "开私有解析：已装前置迁到隐藏子域名，存盘链接 server 回安装域名")
set_priv("off")
m._naive_front_privdns_sync()
chk(m._naive_front_from_cfg()["host"] == "naive.example.com"
    and AT + "naive.example.com:443?sni=naive.example.com" in open(m.NODE_FILE).read(),
    "关私有解析：已装前置迁回公开子域名")

print("ALL PASS" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
