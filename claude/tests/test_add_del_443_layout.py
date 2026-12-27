#!/usr/bin/env python3
"""增删协议的 443 布局（仓库主人 2026-12-25：「把增删这块也改完美，开 PR」）。

443 布局首装定死、增删沿用。以前的坑：reality 直绑机器删掉 reality 再加回来
走随机端口回不到 443 还不提示；reality 直绑/都不用机器加 ws 走自己端口直连
TLS 没说明。现在能自动恢复的自动恢复（443 空着就把新
reality 钉回去），不能的（增删不做布局迁移）屏上说清后果。
"""
import os, sys, io, json, tempfile, contextlib, importlib.util
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location("xy", os.path.join(ROOT, "xy-installer.py"))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)

DOM = "example.com"
def plan(layout, pick_sb=(), pick_xr=(), have_sb=(), have_xr=(), domain=DOM,
         owner=None, free=True):
    return m._add_443_plan(layout, domain, list(have_sb), list(have_xr),
                           list(pick_sb), list(pick_xr), owner, free)
def texts(notes): return " ".join(t for _, t in notes)
def warns(notes): return [t for lv, t in notes if lv == "warn"]

# ── 布局判定：state 三标记 → 布局，老机器 nginx+reality443 归直绑 ──
check("布局：分流", m._443_layout({"domain": DOM, "nginx": "1", "sni_split": "1"}) == "split")
check("布局：前置", m._443_layout({"domain": DOM, "nginx": "1"}) == "front")
check("布局：reality直绑（老机器 nginx=1+reality443=1）",
      m._443_layout({"domain": DOM, "nginx": "1", "reality443": "1"}) == "reality443")
check("布局：都不用", m._443_layout({"domain": DOM}) == "none")
check("布局：没域名 reality直绑", m._443_layout({"reality443": "1"}) == "reality443")

# ── A：reality443 布局加 reality ──
pin, notes = plan("reality443", pick_sb=["reality-vision"], have_xr=["vless-ws"])
check(f"A 443空着：新 reality 钉回 443（{pin}）",
      pin == {"sb": {"reality-vision": 443}, "xray": {}} and "绑回 443" in texts(notes))
pin, notes = plan("reality443", pick_xr=["reality-grpc"])
check("A 只加 xray reality-grpc 也钉回 443", pin["xray"] == {"reality-grpc": 443})
pin, notes = plan("reality443", pick_sb=["reality-vision"], pick_xr=["reality-vision"])
check(f"A 双核心同名只钉一个（sing-box 先，{pin}）",
      pin == {"sb": {"reality-vision": 443}, "xray": {}} and "随机" in texts(notes))
pin, notes = plan("reality443", pick_sb=["reality-vision"],
                  owner=("sb", "reality-vision"))
check("A 443已有主：不钉、明说已有主",
      pin == {"sb": {}, "xray": {}} and "已有" in texts(notes) and "随机" in texts(notes))
pin, notes = plan("reality443", pick_sb=["reality-vision"], free=False)
check("A 443被脚本外服务占：不钉、警告写清原因",
      pin == {"sb": {}, "xray": {}} and warns(notes) and "占" in texts(notes))

# ── B：非前置布局加 ws 类警告；前置/分流无警告 ──
for layout, dom in (("reality443", DOM), ("none", DOM), ("none", "")):
    pin, notes = plan(layout, pick_xr=["vless-ws"], domain=dom)
    check(f"B {layout}/域名={bool(dom)} 加 ws 黄字说明走自己端口+重装才进443、不提限速",
          warns(notes) and "自己端口" in texts(notes) and "重装" in texts(notes)
          and "限速" not in texts(notes))
pin, notes = plan("none", pick_xr=["vless-ws"], domain="")
check("B 没域名加 ws 文案带自签", "自签" in texts(notes))
for layout in ("front", "split"):
    pin, notes = plan(layout, pick_xr=["vless-ws"])
    check(f"B {layout} 加 ws 无警告、报挂 443", not warns(notes) and "443" in texts(notes))

# ── C：前置布局加 reality 提示说清不自动升级分流；分流无此提示 ──
pin, notes = plan("front", pick_sb=["reality-vision"], have_xr=["vless-ws"])
check("C 前置加 reality：随机端口+不自动升级分流+重装选分流",
      pin == {"sb": {}, "xray": {}} and "随机" in texts(notes)
      and "SNI 分流" in texts(notes) and "重装" in texts(notes))
pin, notes = plan("split", pick_sb=["reality-vision"])
check("C 分流加 reality：自动进分流、无重装提示",
      "分流" in texts(notes) and "重装" not in texts(notes) and not warns(notes))
pin, notes = plan("none", pick_sb=["reality-vision"])
check("C 都不用加 reality：随机+重装才上 443",
      "随机" in texts(notes) and "重装" in texts(notes))

# ── D：删除说明 ──
def dnotes(layout, have_sb, have_xr, del_sb, del_xr, owner=None, domain=DOM):
    return m._del_443_notes(layout, domain, have_sb, have_xr, del_sb, del_xr, owner)
n = dnotes("reality443", ["reality-vision"], ["vless-ws"], ["reality-vision"], [],
           owner=("sb", "reality-vision"))
check(f"D 直绑删占443的reality剩ws：443空出+ws不自动前置+加回自动绑回（{texts(n)}）",
      "空出" in texts(n) and "不会自动" in texts(n) and "绑回 443" in texts(n))
n = dnotes("reality443", ["reality-vision", "hy2"], [], ["reality-vision"], [],
           owner=("sb", "reality-vision"))
check("D 直绑删reality无ws：报加回自动绑回", "绑回 443" in texts(n))
n = dnotes("reality443", ["reality-vision"], ["vless-ws"], [], ["vless-ws"],
           owner=("sb", "reality-vision"))
check("D 直绑删ws不动443：无443空出说明", "空出" not in texts(n))
n = dnotes("split", ["reality-vision"], ["vless-ws"], ["reality-vision"], [])
check("D 分流删光reality剩ws：ws仍在443后面", "仍在 443" in texts(n))
n = dnotes("split", ["reality-vision"], ["vless-ws"], [], ["vless-ws"])
check("D 分流删光ws剩reality：reality仍走443分流", "443" in texts(n))
n = dnotes("front", ["hy2"], ["vless-ws"], [], ["vless-ws"])
check("D 前置删光ws：伪装站仍443+加回自动挂回", "伪装站" in texts(n) and "挂回" in texts(n))

# ── flow 层面：add 确认屏出现 ws 警告 ──
st = {"domain": DOM, "host": DOM, "sni": "www.example.com", "prefix": "",
      "nginx": "1", "reality443": "1", "sb": ["reality-vision"], "xray": []}
saved = {k: getattr(m, k) for k in
         ("_stale_protos", "_current_sni", "_pick", "run_asks", "_ask",
          "_node_op_dispatch", "_public_443_owner", "port_free", "recap_lines")}
try:
    m._stale_protos = lambda a, b: ([], [])
    m._current_sni = lambda *a: ""
    picks = iter([[], ["vless-ws"]])
    m._pick = lambda *a, **k: next(picks)
    m.run_asks = lambda *a: None
    m._ask = lambda *a: ""                       # 回车取消，不真装
    m._node_op_dispatch = lambda *a: (_ for _ in ()).throw(AssertionError("不该派发"))
    m._public_443_owner = lambda: ("sb", "reality-vision")
    m.port_free = lambda *a: True
    m.recap_lines = lambda *a: []
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.add_protocols_flow(dict(st), ["reality-vision"], [])
    out = buf.getvalue()
    check("flow：直绑机器加 ws 确认前说明走自己端口、不提限速",
          "自己端口" in out and "重装" in out and "限速" not in out)
finally:
    for k, v in saved.items(): setattr(m, k, v)

# ── flow 层面：_add_apply 把 pinned 真传进 build ──
tmp = tempfile.mkdtemp()
cfg_path = os.path.join(tmp, "config.json")
json.dump({"inbounds": []}, open(cfg_path, "w"))
names = ("ensure_deps", "_ports_in_cfgs", "_stale_protos", "_load_core_cfg", "build_pairs",
         "core_check", "sh", "build_subscription", "read_saved_links",
         "_node_file_parts", "fw_sync", "netprofile_sync", "print_node_links",
         "print_cloud_ports", "_sub_items", "hold_port", "_public_443_owner", "port_free",
         "STATE_FILE", "NODE_FILE", "_CORE_META")
saved = {k: getattr(m, k) for k in names}
got = {}
try:
    m.ensure_deps = lambda: None
    m._ports_in_cfgs = lambda: set()
    m._stale_protos = lambda a, b: ([], [])
    m._load_core_cfg = lambda core: ({"inbounds": []}, [])
    def fake_build(table, picks, pinned=None, dup=None, mark=""):
        got["pinned"] = pinned
        return [({"tag": "reality-vision", "listen": "::",
                  "listen_port": (pinned or {}).get("reality-vision", 23456)},
                 ["vless://x@" + DOM + ":443#reality-vision"])]
    m.build_pairs = fake_build
    m.core_check = lambda *a: (True, "")
    m.sh = lambda *a, **k: ""
    m.build_subscription = lambda *a, **k: None
    m.read_saved_links = lambda: []
    m._node_file_parts = lambda: ([], "")
    m.fw_sync = m.netprofile_sync = lambda: None
    m.print_node_links = lambda *a: None
    m.print_cloud_ports = lambda: None
    m._sub_items = lambda: []
    m.hold_port = lambda *a: True
    m.port_free = lambda *a: True   # CI 非 root 绑不了 443，真探测会误判被占
    m._public_443_owner = lambda: None
    m.STATE_FILE = os.path.join(tmp, "state.json")
    m.NODE_FILE = os.path.join(tmp, "nodes.txt")
    meta = dict(m._CORE_META)
    meta["sb"] = ("sing-box", "sing-box", cfg_path, m.SB, "¹")
    m._CORE_META = meta
    m.G.update({"domain": DOM, "host": DOM, "sni": "www.example.com", "prefix": "",
                "nginx": "1", "reality443": "1", "sni_split": "", "smux": "",
                "hy2_ports": "", "sni_xr": ""})
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m._add_apply(dict(st), ["reality-vision"], [], [], ["vless-ws"])
    check(f"flow：_add_apply 钉回 443 传进 build（{got.get('pinned')}）",
          got.get("pinned") == {"reality-vision": 443})
    check("flow：_add_apply 屏上明说绑回 443", "绑回 443" in buf.getvalue())
finally:
    for k, v in saved.items(): setattr(m, k, v)

print("全部通过" if not bad else f"{bad} 项失败")
sys.exit(1 if bad else 0)
