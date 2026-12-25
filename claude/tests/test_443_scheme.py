#!/usr/bin/env python3
"""443 方案合并成一问（仓库主人 2026-12-25：「那要改的话要改完美」）。

以前 nginx 前置 / SNI 分流 / reality 绑 443 三问连着回车默认开，后面一问会把
前面答应的顶掉：只装 xray 等不能分流的机器一路回车，nginx 前置被 reality
直绑关掉，ws 改走自己端口被运营商限速；命令行单独 --nginx 也不生效。
现在向导只问一问「443 方案」（回车 = 1 = 推荐），CLI flag 组合语义见
_cli_443。SNI 分流是 reality 与网站/ws 同时进 443 的唯一方式，直占只能二选一。
"""
import os, sys, io, contextlib, importlib.util, types
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location("xy", os.path.join(ROOT, "xy-installer.py"))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)

DOM = "node.example"
keys = lambda opts: [k for k, _ in opts]
labels = lambda opts: " ".join(t for _, t in opts)

# ── 选项矩阵（纯函数）：每分支只列适用的，回车 = 第一项 ──
o = m._443_options(DOM, ["reality-vision", "vmess-httpupgrade"], ["vless-ws"])
check(f"可分流+ws：分流/前置/reality直绑/都不用（{keys(o)}）",
      keys(o) == ["split", "nginx", "reality443", "none"] and "ws" in labels(o))
o = m._443_options(DOM, ["reality-vision", "hy2"], [])
check(f"可分流无 ws：四项照列、文案不提 ws（{labels(o)}）",
      keys(o) == ["split", "nginx", "reality443", "none"] and "ws" not in labels(o))
o = m._443_options(DOM, ["hy2"], ["reality-vision", "vless-ws"])
check(f"不可分流+ws+reality：前置默认（保 ws），reality 直绑第二（{keys(o)}）",
      keys(o) == ["nginx", "reality443", "none"])
o = m._443_options(DOM, ["vless-ws"], [])
check(f"不可分流+ws 无 reality：只有前置/都不用，文案不提 reality（{labels(o)}）",
      keys(o) == ["nginx", "none"] and "reality" not in labels(o))
o = m._443_options(DOM, ["hy2"], ["reality-vision"])
check(f"不可分流无 ws 有 reality：reality 直绑默认（同旧回车到底），文案不提 ws（{labels(o)}）",
      keys(o) == ["reality443", "nginx", "none"] and "ws" not in labels(o))
o = m._443_options(DOM, ["hy2", "tuic"], [])
check(f"有域名无 ws 无 reality：前置（伪装站）默认 / 都不用（{keys(o)}）",
      keys(o) == ["nginx", "none"])
o = m._443_options("", ["hy2"], ["reality-vision"])
check(f"没域名有 reality：reality 直绑默认 / 都不用，文案说明做不了前置/分流（{labels(o)}）",
      keys(o) == ["reality443", "none"] and "没域名" in labels(o))
check("没域名无 reality：不问（空选项）", m._443_options("", ["hy2"], []) == [])

# ── 方案 → G 三个开关 ──
check("分流 → nginx=1 reality443= sni_split=1",
      m._443_apply("split", DOM) == ("1", "", "1"))
check("前置 → nginx=1 reality443= sni_split=",
      m._443_apply("nginx", DOM) == ("1", "", ""))
check("reality直绑（有域名）→ nginx 留 :80 续期 reality443=1 sni_split=",
      m._443_apply("reality443", DOM) == ("1", "1", ""))
check("reality直绑（没域名）→ nginx= reality443=1 sni_split=",
      m._443_apply("reality443", "") == ("", "1", ""))
check("都不用 → 三个都关", m._443_apply("none", DOM) == ("", "", ""))

# ── 汇总行每分支都有、文案对得上 ──
check("汇总：分流带 ws", "SNI分流" in m._443_summary("split", DOM, ["reality-vision"], ["vless-ws"])
      and "ws" in m._443_summary("split", DOM, ["reality-vision"], ["vless-ws"]))
check("汇总：分流无 ws 不提 ws",
      "ws" not in m._443_summary("split", DOM, ["reality-vision", "hy2"], []))
check("汇总：前置带 ws 说 ws 进 443",
      "nginx前置" in m._443_summary("nginx", DOM, [], ["vless-ws"]))
check("汇总：前置无 ws 说伪装站",
      "伪装站" in m._443_summary("nginx", DOM, ["hy2"], []))
s = m._443_summary("reality443", DOM, [], ["reality-vision", "vless-ws"])
check(f"汇总：reality 直绑写协议名与 ws 走自己端口（{s}）",
      "reality直绑443" in s and "reality-vision" in s and "ws" in s)
check("汇总：都不用", "都不用" in m._443_summary("none", DOM, ["hy2"], []))

# ── CLI flag 矩阵（纯函数）──
SB_RV, XR_RV = ["reality-vision"], ["reality-vision"]
def cli(**kw):
    d = dict(nginx=False, reality443=False, no_reality443=False, sni_split=False,
             domain=DOM, sb_names=SB_RV, xr_names=[])
    d.update(kw)
    return m._cli_443(**d)
check("CLI 无 flag：旧行为 reality443 默认开、前置关", cli() == ("", "1", ""))
check("CLI --nginx 单独：前置真的生效、reality443 关", cli(nginx=True) == ("1", "", ""))
check("CLI --sni-split：分流开、reality443 关", cli(sni_split=True) == ("1", "", "1"))
check("CLI --no-reality-443 单独：都关", cli(no_reality443=True) == ("", "", ""))
check("CLI --nginx --no-reality-443：前置开",
      cli(nginx=True, no_reality443=True) == ("1", "", ""))
check("CLI --reality-443 单独：直绑开、前置关（同旧默认）",
      cli(reality443=True) == ("", "1", ""))
check("CLI --nginx --reality-443 --sni-split：分流同时满足",
      cli(nginx=True, reality443=True, sni_split=True) == ("1", "", "1"))
check("CLI --sni-split --no-reality-443：分流照开",
      cli(sni_split=True, no_reality443=True) == ("1", "", "1"))
def cli_err(label, needle, **kw):
    try:
        cli(**kw); check(label, False)
    except ValueError as e:
        check(f"{label}（{e}）", needle in str(e))
cli_err("CLI --nginx + --reality-443 无分流：冲突报错", "--sni-split",
        nginx=True, reality443=True)
cli_err("CLI --reality-443 + --no-reality-443：冲突报错", "不能同时",
        reality443=True, no_reality443=True)
cli_err("CLI --nginx 缺域名：报错", "--domain", nginx=True, domain="")
cli_err("CLI --sni-split 缺域名：报错", "--domain", sni_split=True, domain="")
cli_err("CLI --sni-split sing-box 没选 reality-vision：报错", "reality-vision",
        sni_split=True, sb_names=["hy2"], xr_names=XR_RV)
cli_err("CLI --reality-443 没选 reality：报错", "reality",
        reality443=True, sb_names=["hy2"], xr_names=[])

# ── _cli_validate 在 takeover 之前拦（ap.error 退出）──
class FakeAp:
    def error(self, msg):
        raise SystemExit(msg)
def validate(**kw):
    a = types.SimpleNamespace(domain=DOM, email="", sni="", sni_xr="", hy2_ports="",
                              sb="reality-vision", xray="", nginx=False, reality_443=False,
                              no_reality_443=False, sni_split=False)
    for k, v in kw.items():
        setattr(a, k, v)
    try:
        m._cli_validate(a, FakeAp()); return ""
    except SystemExit as e:
        return str(e)
check("校验：--nginx 无域名当场报错", "--domain" in validate(nginx=True, domain=""))
check("校验：--sni-split --sb all 放行（all 含 reality-vision）",
      validate(sni_split=True, sb="all") == "")
check("校验：--sni-split 老别名 vless-reality-vision 也认",
      validate(sni_split=True, sb="vless-reality-vision") == "")
check("校验：--nginx --reality-443 冲突当场报错",
      "--sni-split" in validate(nginx=True, reality_443=True))

# ── 向导集成：答案序列里 443 只问一问 ──
def run_wizard(domain, sb, xr, scheme_answers, sni_answer="www.boeing.com"):
    prompts = []
    m._pick = lambda title, opts, default=None: list(xr) if "xray" in title else list(sb)
    m._installed_state = lambda: ({}, [], [])
    m.read_saved_links = lambda: []
    m.cert_info = lambda: {"exists": False, "domain": "", "wildcard": False, "issuer": "", "secs": 0}
    m.ask_reality_sni = lambda *a, **k: (sni_answer, False)
    m._ask_free = lambda p="": ""
    m.run_asks = lambda *a, **k: None
    m.recap_lines = lambda *a, **k: []
    ans = iter([domain, "1"] + list(scheme_answers) + ["n"])   # 域名、双核、443方案…、确认开始答 n
    def ask(p=""):
        prompts.append(p)
        return next(ans, "")
    m._ask = ask
    m.G.update({"nginx": "?", "reality443": "?", "sni_split": "?"})
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        m.install_flow()
    return prompts, buf.getvalue(), (m.G.get("nginx"), m.G.get("reality443"), m.G.get("sni_split"))

p, out, g = run_wizard(DOM, ["reality-vision", "vmess-httpupgrade"], ["vless-ws"], [""])
check(f"向导可分流回车 = SNI 分流，汇总报分流（{g}）",
      g == ("1", "", "1") and "443方案" in out and "SNI分流" in out)
check("向导只问一问 443（旧三问提示都不出现）",
      sum("443 方案" in x for x in p) == 1
      and not any("用 nginx 前置" in x or "把主力 reality 绑到" in x for x in p))
p, out, g = run_wizard(DOM, ["hy2"], ["reality-vision", "vless-ws"], [""])
check(f"向导不可分流+ws 回车 = nginx 前置（不再被 reality 直绑顶掉）（{g}）",
      g == ("1", "", "") and "nginx前置" in out)
p, out, g = run_wizard(DOM, ["hy2"], ["reality-vision", "vless-ws"], ["2"])
check(f"向导不可分流+ws 选 2 = reality 直绑，汇总写明 ws 走自己端口（{g}）",
      g == ("1", "1", "") and "reality直绑443" in out)
p, out, g = run_wizard(DOM, ["hy2"], ["reality-vision", "vless-ws"], ["9", "x", "3"])
check(f"向导非法输入重问、最后选 3 = 都不用（{g}，问了 {sum('443 方案' in x for x in p)} 次）",
      g == ("", "", "") and sum("443 方案" in x for x in p) == 3 and "都不用" in out)
p, out, g = run_wizard(DOM, ["hy2"], ["reality-vision"], [""])
check(f"向导不可分流无 ws 回车 = reality 直绑（{g}）", g == ("1", "1", ""))
p, out, g = run_wizard("", ["hy2"], ["reality-vision"], [""])
check(f"向导没域名有 reality 回车 = reality 直绑（{g}）",
      g == ("", "1", "") and "reality直绑443" in out)
p, out, g = run_wizard("", ["hy2"], [], [])
check(f"向导没域名无 reality 不问 443、汇总报都不用（{g}）",
      g == ("", "", "") and not any("443 方案" in x for x in p) and "都不用" in out)
p, out, g = run_wizard(DOM, ["reality-vision", "hy2"], [], ["2"], sni_answer=DOM)
check(f"向导偷自己：选了前置也强制 SNI 分流并说明（{g}）",
      g == ("1", "", "1") and "偷自己" in out and "SNI分流" in out)

print("ALL PASS" if not bad else f"{bad} 项没过"); sys.exit(1 if bad else 0)
