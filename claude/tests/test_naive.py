#!/usr/bin/env python3
"""naive 协议（仓库主人 2026-12-27：「现在如果这两大核心都支持我真的有点想加进去」
「naive这个协议没有域名就不允许出在选择里面」）：
一个入站 TCP+UDP 双听出 naive-tcp / naive-quic 两个节点（TCP 名带 -tcp，仓库主人同日定）；
老链接的 naive 段渲染时规范化成 naive-tcp，已装机器刷新订阅就改名；没域名不出现在任何选择里；
回车默认不带（手动勾才装）；mihomo / sing-box 订阅认，小火箭不写（配置行写法
查不到可靠来源，不瞎写）；聚合能解析成员机的 naive 链接。"""
import os, sys, io, json, tempfile, contextlib, importlib.util
os.environ["BGP_DIR"] = tempfile.mkdtemp()
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location("xy", os.path.join(ROOT, "xy-installer.py"))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)

# ── 协议表与 builder ──────────────────────────────────────────────────────
rec = m.SB.get("naive", {})
check("SB 含 naive，cert/tcp_udp/domain_only/no_default 全开",
      all(rec.get(k) for k in ("cert", "tcp_udp", "domain_only", "no_default")))
m.G.update(domain="example.com", host="example.com", prefix="🇺🇸")
m.ensure_acme = lambda: ("/tmp/cert.pem", "/tmp/key.pem", False)
ib, lks = m.sb_naive(23456, "🇺🇸·naive")
check("入站不写 network = TCP+UDP 双听", "network" not in ib and ib["type"] == "naive")
check("入站 TLS server_name 是域名、带证书路径",
      ib["tls"]["server_name"] == "example.com" and ib["tls"]["certificate_path"])
check("双链接 naive+https / naive-quic，同账号同端口，名 naive-tcp / naive-quic",
      len(lks) == 2 and lks[0].startswith("naive+https://")
      and lks[1].startswith("naive+quic://")
      and lks[0].split("#")[0].replace("https", "quic") == lks[1].split("#")[0]
      and lks[0].endswith("naive-tcp") and lks[1].endswith("naive-quic"))

# build：一个入站、两条链接；端口按 both 占位
seen_proto = []
m.next_port = lambda proto="tcp": seen_proto.append(proto) or 23457
ins, links = m.build(m.SB, ["naive"])
check("build naive：1 入站 2 链接、端口按 both 挑",
      len(ins) == 1 and len(links) == 2 and seen_proto == ["both"])

# hold_port both：TCP 先占住，再补 UDP，两边都算占
import socket
s1 = socket.socket(); s1.bind(("127.0.0.1", 0)); p = s1.getsockname()[1]; s1.close()
check("hold_port both 占住且重复调用不误报", m.hold_port(p, "both") and m.hold_port(p, "tcp")
      and m.hold_port(p, "udp") and m._HELD_PROTOS.get(p) == {"tcp", "udp"}
      and not m.port_free(p, "udp"))
m._release_port(p)
check("松开后两边都空", m.port_free(p, "tcp") and m.port_free(p, "udp"))

# 防火墙：naive 入站 TCP+UDP 都放行
_fwdir = tempfile.mkdtemp(); m.SB_DIR = _fwdir
json.dump({"inbounds": [ib]}, open(os.path.join(_fwdir, "config.json"), "w"))
want = m._fw_wanted()
check("防火墙 wanted 含 naive 端口 TCP+UDP",
      (23456, "tcp") in want and (23456, "udp") in want)

# ── 没域名：三入口都不出现 ────────────────────────────────────────────────
check("没域名选择列表不含 naive、有域名含",
      "naive" not in m._sb_options("") and "naive" in m._sb_options("example.com"))
check("没域名自签告警名单不提 naive", "naive" not in m.selfsigned_risky(list(m.SB), []))

class Stop(Exception):
    pass
def install_pick(domain, core, xr_pick=None):
    seen = {}
    def pick(title, opts, default=None):
        seen[title] = (list(opts), list(default) if default is not None else None)
        if "xray" in title:
            return list(xr_pick) if xr_pick is not None else list(default or [])
        raise Stop
    m._pick = pick
    m._installed_state = lambda: ({}, [], [])
    m.read_saved_links = lambda: []
    m.cert_info = lambda: {"exists": False, "domain": "", "wildcard": False,
                           "issuer": "", "secs": 0}
    ans = iter([domain, core])
    m._ask = lambda p="": next(ans, "")
    with contextlib.redirect_stdout(io.StringIO()):
        try:
            m.install_flow()
        except (Stop, SystemExit, StopIteration):
            pass
    return next(v for k, v in seen.items() if "sing-box" in k)

opts, dflt = install_pick("", "1")
check(f"没域名双核：列表与回车默认都无 naive（{opts}）",
      "naive" not in opts and "naive" not in (dflt or []))
opts, dflt = install_pick("example.com", "1")
check("有域名双核：列表有 naive、回车默认不带",
      "naive" in opts and "naive" not in (dflt or []))
opts, dflt = install_pick("example.com", "3")
check("有域名单 sing-box：回车默认不带 naive、其余全带",
      "naive" not in (dflt or []) and set(dflt) == set(m.SB) - {"naive"})
opts, dflt = install_pick("", "3")
check("没域名单 sing-box：列表无 naive（0/all 也选不到）", "naive" not in opts)

# 添加列表：没域名不显示
def add_opts(domain):
    seen = {}
    def pick(title, opts, default=None):
        seen[title] = list(opts)
        return []
    m._pick = pick
    m._stale_protos = lambda a, b: ([], [])
    m._restore_state_to_G = lambda st: m.G.update(domain=domain)
    with contextlib.redirect_stdout(io.StringIO()):
        m.add_protocols_flow({}, [], [])
    return next(v for k, v in seen.items() if "sing-box" in k)
check("添加列表没域名无 naive、有域名有",
      "naive" not in add_opts("") and "naive" in add_opts("example.com"))

# CLI：点名 naive 没域名报错；--sb all 没域名也报错；有域名放行
import argparse
class NS: pass
def cli(domain, sb):
    a = NS(); a.domain, a.sb, a.xray = domain, sb, ""
    a.email = a.sni = a.sni_xr = a.hy2_ports = ""
    a.nginx = a.reality_443 = a.no_reality_443 = a.sni_split = False
    ap = argparse.ArgumentParser()
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            m._cli_validate(a, ap)
        return ""
    except SystemExit:
        return "err"
check("CLI --sb naive 没域名报错", cli("", "naive") == "err")
check("CLI --sb all 没域名报错（展开含 naive）", cli("", "all") == "err")
check("CLI --sb naive 有域名放行", cli("example.com", "naive") == "")
check("CLI --sb hy2 没域名放行", cli("", "hy2") == "")

# ── 三格式订阅 ────────────────────────────────────────────────────────────
ylines, nodes = m.parse_nodes(lks)
check("mihomo 节点两条、protocol https/quic、udp-over-tcp 开",
      len(nodes) == 2
      and {d["protocol"] for _, d in nodes} == {"https", "quic"}
      and all(d["type"] == "naive" and d["udp-over-tcp"] == "true"
              and d["username"] and d["password"] for _, d in nodes))
check("mihomo yaml 行含 type: naive", sum('type: "naive"' in y for y in ylines) == 2)

sb_outs = [m.mihomo_to_sb_outbound(k, d) for k, d in nodes]
check("sing-box outbound 两条、quic 一开一关、tls server_name 域名",
      len(sb_outs) == 2 and {o["quic"] for o in sb_outs} == {True, False}
      and all(o["type"] == "naive" and o["tls"]["server_name"] == "example.com"
              and o["udp_over_tcp"]["enabled"] for o in sb_outs))
check("sing-box 两节点 tag 不同且 TCP 那个叫 naive-tcp",
      sb_outs[0]["tag"] != sb_outs[1]["tag"] and sb_outs[0]["tag"].endswith("naive-tcp")
      and sb_outs[1]["tag"].endswith("naive-quic"))
check("mihomo 节点名 naive-tcp / naive-quic、协议键对上",
      [d["name"] for _, d in nodes] == ["🇺🇸·naive-tcp", "🇺🇸·naive-quic"]
      and [k for k, _ in nodes] == ["naive-tcp", "naive-quic"])

check("小火箭配置行不写 naive（写法无可靠来源）",
      all(m.shadowrocket_line(d["name"], d) is None for _, d in nodes))
# 节点订阅模式也不抄 naive 链接（小火箭会静默丢掉）
m.sr_sub_mode = lambda: True
m.fetch_tpl = lambda url: "[Proxy]\n" + m.A_NODES + "\n[Proxy Group]\n" + m.A_GROUPS + "\n"
m.SR_FILE = os.path.join(tempfile.mkdtemp(), "sr.conf")
m.SR_NODES_FILE = os.path.join(tempfile.mkdtemp(), "sr.txt")
m._sr_nodes_link = lambda: None
m.build_shadowrocket_sub(nodes, "example.com")
check("小火箭节点订阅不含 naive 链接",
      not os.path.exists(m.SR_NODES_FILE)
      or "naive" not in open(m.SR_NODES_FILE).read())

# 聚合：成员机 naive 链接被收进来并改名
# 直接验 _NODE_SCHEMES 与改名管线（aggregated_links 本体要成员机配置，另有测试覆盖）
check("聚合认 naive+https / naive+quic 前缀",
      all(u.startswith(m._NODE_SCHEMES) for u in lks))
renamed = [m._sep_name(m._link_name(u)) for u in lks]
check(f"聚合改名两节点不撞名（{renamed}）", renamed[0] != renamed[1]
      and renamed[0].endswith("naive-tcp") and renamed[1].endswith("naive-quic"))
check("naive-tcp / naive-quic 链接归属 naive 协议（删/加对账）",
      m._link_core_proto(lks[0]) == ("naive", "sb")
      and m._link_core_proto(lks[1]) == ("naive", "sb"))

# 已装机器的旧链接（fragment 还是 ·naive）：渲染规范化改名，不用重装
old = lks[0].replace("naive-tcp", "naive")
check("旧链接名规范化成 naive-tcp", m._sep_name(m._link_name(old)) == "🇺🇸·naive-tcp")
_, old_nodes = m.parse_nodes([m._link_rename(old, m._sep_name(m._link_name(old)))])
check("旧链接生成订阅节点名 naive-tcp", old_nodes[0][1]["name"] == "🇺🇸·naive-tcp"
      and old_nodes[0][0] == "naive-tcp")
check("旧链接直解析也改名（link_to_proxy 兜底）",
      m.link_to_proxy(old)["name"] == "🇺🇸·naive-tcp")
check("旧链接归属仍是 naive 协议（删得掉）", m._link_core_proto(old) == ("naive", "sb"))

print("ALL PASS" if not bad else f"{bad} 项没过"); sys.exit(1 if bad else 0)
