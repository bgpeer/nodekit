#!/usr/bin/env python3
# cn-block.py —— 屏蔽中国域名/IP（sing-box + xray 服务端路由，两核共用同一套放行规则）+ 白名单放行
# 独立文件，方便单独维护；nodekit 主脚本(xy-installer.py)通过子进程调用：
#   python3 cn-block.py            交互菜单
#   python3 cn-block.py apply      按已存状态重新注入（未开启则直接跳过）——重装后自动调用
#   python3 cn-block.py refresh    屏蔽规则 + 放行名单有变化才刷新并重启（cron 每天北京 02:55 调用，任何时区 / 夏令时都对）
#   python3 cn-block.py remove     卸载屏蔽规则
#
# 规则集用 sing-box 远程 srs（.srs binary），并挂 cron 每天北京时间 02:55 定点刷新（屏蔽规则 + 放行名单一起，菜单 5 可关）：
#   CN 域名 geosite/geolocation-cn.srs、CN IP geoip/cn.srs → reject
#   白名单（作者名单对齐 vps-net/whitelist-inject.sh 的 WHITELIST_TAGS）→ 命中直连放行
# xray 没有 srs：routing 里 geosite:/geoip: 引用 + Loyalsoldier 原版 dat（同家宽分流的
# dat 机制：放 XRAY_DIR、unit 带 XRAY_LOCATION_ASSET、缺了下载/超 7 天刷新/失败留旧；
# dat 不齐或类别不在 dat 里自动降级，不让整份配置起不来）。放行规则两核同一套：
# 手动（域名/IP/geosite/geoip，永远放行）→ 作者/自定义名单 → CN 域名/IP 拦，
# 顺序 BT > cn-block > 家宽 > 直出（xray 规则带 ruleTag cnblk- 前缀，清理只认它，
# 家宽/BT 规则不误删）。菜单 11 开关一处控制两核。
import os, re, ast, sys, json, time, hashlib, ipaddress, subprocess, urllib.request, urllib.error

# 出网请求统一的 User-Agent。原来各脚本各报各的家门（xy-installer / media-stack /
# vps-check / net-optimize / xy-sub），等于主动告诉沿途任何人「这台机器在跑 nodekit」——
# GitHub、jsDelivr、公共反代、ip-api 都看得到。换成最常见的 curl 串：不自报家门，
# 而且脚本里 urllib 和 curl 两条路发出去的请求看起来是一致的，不会一台机器两副面孔。
# 别指望它防指纹：TLS 握手特征、请求头顺序照样能认出是 Python。这一步只是不主动声明身份。
HTTP_UA = "curl/8.5.0"

# 跟 xy-installer.py 同一套（菜单 11 是子进程跑本文件，主脚本那份管不到这里）
# 【菜单编号统一高亮】（独占一行的「  3. xx」和并排的「1. a   2. b」都算）仓库主人：「像这种被选项数字 0-20 可以做成高亮的吗，包括里面的选项数字，所有的只要是被选项
# 数字都变成高亮……跟下面的 bgpeer 一样的颜色」。不去改几十处菜单代码：屏幕上每一行「行首空格 + 1~2 位数字 + 点 +
# 空格」的，数字那段换成 bgpeer 同色（粗体绿 1;32）。只在直接印到终端时上色 —— 进日志 / 管道 / 测试的照旧是纯文本。
import builtins as _builtins
import shutil
import sys as _sys
_MENU_NUM_RE = re.compile(r"(^[ \t]*|(?<=  ))(\d{1,2}\.)(?=\s)", re.M)   # 行首的，或并排的（前面两个空格）


_MENU_SEEN = set()                        # 这一屏印出来的编号；问「请选择」时打的是这里面的，才回头染绿（见 _ask_paint）


def _menu_num_paint(m):
    _MENU_SEEN.add(m.group(2)[:-1])
    return f"{m.group(1)}\033[1;32m{m.group(2)}\033[0m"


def _ask_paint(prompt_shown, v, seen):
    """打完回车之后：打的是菜单上有的编号 → 把这一行重印一遍、数字染成同色；菜单上没有的照旧普通颜色。

    仓库主人：「这个输入只有上面预设好了的才变成高亮，如果你输入的上面是没有的应该就是普通的颜色」。
    打字那一刻是终端自己回显的，还不知道最后打什么，所以只能回车后回头重印。整行放不下一行（会折行）
    就不重印，免得把上一行盖花。"""
    try:
        if not v or v not in seen or not _sys.stdout.isatty():
            return
        cols = shutil.get_terminal_size((60, 20)).columns
        wide = sum(2 if ord(ch) > 0x2E80 else 1 for ch in prompt_shown + v)
        if wide >= cols:
            return
        _builtins.print(f"\033[1A\r\033[2K{prompt_shown}\033[1;32m{v}\033[0m", flush=True)
    except Exception:
        pass


# 【不带点的编号也算】子菜单大多写成「  1 修改配置」「1 作者模板   2 自定义模板   0 返回」，上面那条只认
# 「1.」，于是只有主菜单亮、里面几层全是白的。仓库主人：「我当时是想把所有的需要输入按钮的都要做成高亮」。
# 不带点的数字太容易撞上普通文字（「  80 端口被占」「  5 条候选」），所以收得紧：
#   · 只认 0~29；后面空格隔开紧跟中文（量词「条个台次秒分……」不算），
#     独占一行的单个数字后面跟英文也算（「  1 smux 开关」「  4 Emby 证书」）；
#   · 并排的要前面至少三个空格（菜单项之间都是三四个空格），或紧跟中文冒号（「计费方式：1 双向相加」）。
_MENU_BARE_RE = re.compile(r"(^[ \t]+|(?<=   )|(?<=：))([12]?\d)( +)(?=(\S))", re.M)
_MENU_UNIT = "条个台次秒分小天行项端倍位张份组路周月年号字块元"


def _menu_bare_paint(m):
    head, num, gap, nxt = m.groups()
    cjk = "\u4e00" <= nxt <= "\u9fff" and nxt not in _MENU_UNIT
    word = bool(head) and len(num) == 1 and nxt.isascii() and nxt.isalpha()
    if not (cjk or word):
        return m.group(0)
    _MENU_SEEN.add(num)
    return f"{head}\033[1;32m{num}\033[0m{gap}"


def _menu_paint(s):
    return _MENU_BARE_RE.sub(_menu_bare_paint, _MENU_NUM_RE.sub(_menu_num_paint, s))


def print(*args, **kw):                   # noqa: A001 —— 故意盖住内置 print，见上
    try:
        f = kw.get("file") or _sys.stdout
        if args and isinstance(args[0], str) and f is _sys.stdout and f.isatty():
            args = (_menu_paint(args[0]),) + args[1:]
    except Exception:
        pass
    return _builtins.print(*args, **kw)

SB_DIR  = "/etc/sing-box"
SB_BIN  = "/usr/local/bin/sing-box"
XRAY_DIR = "/usr/local/etc/xray"
XRAY_BIN = "/usr/local/bin/xray"
# xray 的 geosite:/geoip: 引用靠 Loyalsoldier 原版 dat（bgpeer/rules 的类别就是从这两份
# dat 拆的，类别对得上；同 xy-installer 家宽分流的 HOME_DAT_URLS，两边共用同一份文件）
DAT_URLS = {
    "geosite": "https://raw.githubusercontent.com/Loyalsoldier/v2ray-rules-dat/release/geosite.dat",
    "geoip":   "https://raw.githubusercontent.com/Loyalsoldier/geoip/release/geoip.dat",
}
BGP_DIR = "/etc/bgpeer"
CNBLOCK_FILE = BGP_DIR + "/cnblock.json"        # 记住是否开启 + 白名单来源
SELF_PATH    = BGP_DIR + "/cn-block.py"          # cron 调用的本地副本
CRON_FILE    = "/etc/cron.d/bgpeer-cnblock"      # 每日定点刷新规则集
CRON_LOG     = "/var/log/bgpeer-cnblock.log"
# 每天自动更新的北京时刻。仓库主人 11/01：「屏蔽规则和放行规则一起更新……每天 2:55」。
# 02:50 节点脚本自更新先跑（同一个排队器 bgpeer-jobq，一个跑完再跑下一个，不会撞），这里紧跟着，
# 正好用上刚更新的作者名单；03:05 起 net-optimize / nginx / 三大配置排在后面。
REFRESH_AT   = (2, 55)
SELF_URL     = "https://raw.githubusercontent.com/bgpeer/nodekit/main/cn-block.py"
SELF_SHA256SUMS_URL = "https://raw.githubusercontent.com/bgpeer/nodekit/main/SHA256SUMS"
# 本脚本的版本号：自更新「只升不降」用（_self_update_copy 照抄 net-optimize.py 的 auto_update）。
# 手动改，只动最后一位（1.0.0 → 1.0.1 → … → 1.0.99 → 1.1.0），跟 net-optimize.py 的 VERSION 一个规矩；
# 主脚本的 ensure_remote_script 也认这个 VERSION，进菜单拉新版时同样不降级。
VERSION = "1.0.1"
SELFUPD_OFF  = BGP_DIR + "/selfupdate.off"       # 菜单 20 关了脚本自动更新：这里也不换自己
# 规则集优先走 jsDelivr 镜像（不受 GitHub raw 的 429 限流），回退 raw。
RULES_CDN    = "https://cdn.jsdelivr.net/gh/bgpeer/rules@main/geo"
RULES_RAW    = "https://raw.githubusercontent.com/bgpeer/rules/main/geo"
# 作者放行白名单：这些 CN 服务照常直连，其余 CN 一律拦
CN_WHITELIST = [
  "bytedance", 
  "tiktok", 
  "category-games-!cn", 
  "bilibili",
  "xiaohongshu", 
  "alibaba", 
  "tencent", 
  "kuaishou",
  "geolocation-!cn"
]

# ── 写死的单条放行（改这里 = 所有装了本脚本的机器都生效）───────────────────────
# 和菜单「4 单条放行域名/IP」是同一套机制，两边的条目会合并、自动去重。区别：
#   · 写在这里     → 跟着脚本走，改一次全网生效；但只能改【仓库里的】cn-block.py，
#                    因为 VPS 上的 /etc/bgpeer/cn-block.py 每次进菜单都会被重新下载覆盖
#   · 菜单里加     → 只对这台机器生效，存在 /etc/bgpeer/cnblock.json，更新脚本不会丢
# 域名和 IP 分开两个列表，各自只按自己的类型校验，不做自动识别，避免把打错的 IP
# （如 999.1.1.1）当成域名收下变成一条永不命中的死规则。
ALLOW_DOMAINS = [
    # "example.com",        # 后缀匹配：连同它的所有子域一起放行
]
ALLOW_IPS = [
    # "1.2.3.4",            # 单个 IP，自动补成 /32
    # "10.0.0.0/8",         # CIDR
    # "2001:db8::/32",      # IPv6 也行
]

# ── 屏上排版小工具（同 xy-installer.py，CLAUDE.md 第五节「排版要整齐干净」）──────────
def _hl(code, text):
    return f"\033[{code}m{text}\033[0m" if _sys.stdout.isatty() else text

def ui_title(text):
    print("\n" + "=" * 60 + f"\n  {text}\n" + "=" * 60)

def ui_line():
    print("-" * 60)

def ui_items(items):
    for num, name, cur in items:
        print(f"  {num}. {name}" + (f"　当前：{cur}" if cur not in (None, "") else ""))

def ui_tip(text):
    print("  " + _hl("1;33", f"提示：{text}"))

def ui_kv(label, value):
    print(f"  {_hl('36', label + '：')}{value}")

def ui_url(label, url, code="1;32"):
    print(_hl("1;33", f"▸ {label}"))
    print(_hl(code, url) if url else _hl("2", "（还没有）"))


def sh(cmd, check=True):
    r = subprocess.run(cmd, shell=True, text=True, capture_output=True)
    if check and r.returncode:
        raise RuntimeError((r.stderr or r.stdout).strip())
    return r.stdout.strip()

def _ask(prompt=""):
    """交互输入：优先读 /dev/tty，使 curl|python3 管道下仍可交互。"""
    try:
        with open("/dev/tty", "r") as t:
            _seen = set(_MENU_SEEN)
            _MENU_SEEN.clear()
            print(prompt, end="", flush=True)
            line = t.readline()
            if line == "":
                raise EOFError
            v = line.rstrip("\n").strip()
            _ask_paint(prompt, v, _seen)
            return v
    except (OSError, EOFError):
        return input(prompt).strip()

def _mirrors(url):
    """raw.githubusercontent 常被限流(429)，补上 jsDelivr 镜像作兜底。"""
    urls = [url]
    m = re.match(r"https://raw\.githubusercontent\.com/([^/]+)/([^/]+)/([^/]+)/(.+)", url)
    if m:
        o, repo, br, path = m.groups()
        urls.append(f"https://cdn.jsdelivr.net/gh/{o}/{repo}@{br}/{path}")
        urls.append(f"https://fastly.jsdelivr.net/gh/{o}/{repo}@{br}/{path}")
    return urls

def fetch_url(url):
    """带重试 + 镜像兜底的拉取，缓解 GitHub 429 限流。"""
    last = None
    for rd in range(2):
        for u in _mirrors(url):
            try:
                req = urllib.request.Request(u, headers={"User-Agent": HTTP_UA})
                return urllib.request.urlopen(req, timeout=15).read().decode()
            except Exception as e:
                last = e
        time.sleep(2 * (rd + 1))
    raise last

def cnblock_load():
    try: d = json.load(open(CNBLOCK_FILE))
    except Exception: d = {}
    if not isinstance(d, dict):
        d = {}
    if "wl_mode" not in d:
        # 放行名单默认「不放行」（仓库主人 10/30：「我还没点他他为什么就有作者名单」）。以前开着、没选过名单的
        # 用的是当时的默认作者名单——照旧作者名单，不悄悄换掉（换了抖音 / 微信这些走节点就被拦）
        d["wl_mode"] = "author" if d.get("enabled") else "none"
    return d

def _write_json(path, obj):
    """原子写：先写临时文件再 replace，进程中途被杀也不会留下写了一半的配置。"""
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)

def cnblock_save(d):
    os.makedirs(BGP_DIR, exist_ok=True)
    _write_json(CNBLOCK_FILE, d)

def _http_code(url):
    """HEAD 探测 HTTP 状态码。不走 shell（url 可能含外部内容，避免注入）。"""
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": HTTP_UA})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return str(r.status)
    except urllib.error.HTTPError as e:
        return str(e.code)
    except Exception:
        return "000"

def _rule_url(rel):
    """选规则集 URL（rel 形如 'geosite/geolocation-cn.srs'）：
       - 优先 jsDelivr、回退 raw，确认能拿到 200 就用它；
       - 只是临时拉不到（429/超时/5xx 等）时，仍返回 jsDelivr 地址「先注入着」，
         sing-box 会在 24h 自动更新时重新拉——不因一时限流拖累其它能用的规则集；
       - 只有两个源都明确 404（压根不存在，如 wildrift）才返回 '' 跳过。"""
    codes = []
    for base in (RULES_CDN, RULES_RAW):
        u = f"{base}/{rel}"
        c = _http_code(u)
        if c == "200":
            return u
        codes.append(c)
    if all(c == "404" for c in codes):                   # 确认不存在 → 跳过
        return ""
    return f"{RULES_CDN}/{rel}"                           # 临时拉不到 → 先注入，交给自动更新重拉

def _is_cnblk_rule(r):
    """判断一条 route.rule 是不是本脚本注入的（引用了 cnblk- 开头的规则集）。"""
    rs = r.get("rule_set")
    if isinstance(rs, str):  return rs.startswith("cnblk-")
    if isinstance(rs, list): return any(str(x).startswith("cnblk-") for x in rs)
    return False

# ── 单条放行（域名 / IP）──────────────────────────────────────────────────────
# 规则集白名单是「整组放行」(bilibili、tencent 这种)，粒度太粗；这里补一个单条的口子，
# 用 sing-box 的 inline rule_set 实现（tag 同样以 cnblk- 开头，复用现有的清理逻辑，
# 不会重复注入）。域名按【后缀】匹配：填 example.com 连它的子域一起放行。
_DOM_RE = re.compile(
    r"^(?=.{1,253}$)[A-Za-z0-9_]([A-Za-z0-9_-]{0,61}[A-Za-z0-9_])?"
    r"(\.[A-Za-z0-9_]([A-Za-z0-9_-]{0,61}[A-Za-z0-9_])?)+$")

def _clean(s):
    """去掉常见的前缀/大小写/结尾点等写法差异。"""
    s = (s or "").strip().lower().rstrip(".")
    for p in ("*.", "+.", "."):
        if s.startswith(p):
            s = s[len(p):]
    return s

def norm_domain(s):
    """只按【域名】校验，返回规范化域名或 (None, 原因)。中文域名转 punycode。"""
    s = _clean(s)
    if not s:
        return None, "不能为空"
    if ":" in s or re.fullmatch(r"[\d.]+(/\d+)?", s):
        return None, "这看着是 IP，请写到 IP 列表里"
    if not s.isascii():
        try:
            s = s.encode("idna").decode()
        except Exception:
            return None, "域名含无法编码的字符"
    if not _DOM_RE.match(s):
        return None, "不是合法域名"
    return s, ""

def norm_ip(s):
    """只按【IP / CIDR】校验，返回规范化 CIDR 或 (None, 原因)。单个 IP 自动补掩码。"""
    s = _clean(s)
    if not s:
        return None, "不能为空"
    try:
        return str(ipaddress.ip_network(s, strict=False)), ""
    except ValueError:
        return None, "不是合法 IP/CIDR"

def parse_wl_entry(s):
    """菜单交互用：自动判断是域名还是 IP，返回 ('ip'|'domain', 值) / (None, 原因)。
       先试 IP——域名正则也能匹配 1.2.3.4，顺序反了会把 IP 当域名。
       看着像 IP 却解析失败（999.1.1.1）直接报错，不默默当成永不命中的域名。"""
    s = _clean(s)
    if not s:
        return None, "不能为空"
    v, _ = norm_ip(s)
    if v:
        return "ip", v
    if ":" in s or re.fullmatch(r"[\d.]+(/\d+)?", s):
        return None, "IP/CIDR 格式不对"
    v, why = norm_domain(s)
    return ("domain", v) if v else (None, why)

def _script_custom():
    """脚本里写死的单条放行。域名/IP 分开校验，写错的跳过并提示，不让它污染配置。"""
    doms, ips = [], []
    for raw in ALLOW_DOMAINS:
        v, why = norm_domain(raw)
        if v:
            doms.append(v)
        else:
            print(f"  跳过 ALLOW_DOMAINS 里的 {raw!r}：{why}")
    for raw in ALLOW_IPS:
        v, why = norm_ip(raw)
        if v:
            ips.append(v)
        else:
            print(f"  跳过 ALLOW_IPS 里的 {raw!r}：{why}")
    return doms, ips

def _link_custom(cfg):
    """自定义链接里的单条放行（域名/IP）。只在选了「自定义名单」时才算数。"""
    if cfg.get("wl_mode") != "custom":
        return [], []
    d = _link_data(cfg)
    return (d[1], d[2]) if d else ([], [])

def _wl_custom(cfg):
    """单条放行的最终列表 = 脚本写死的 + 自定义链接里的 + 菜单加的，按顺序去重。
       存量条目也过一遍规范化：手改过 cnblock.json 时 8.8.8.8 与 8.8.8.8/32
       会被当成两条而去重失败，统一成 CIDR 形式才能真正去重。"""
    sd, si = _script_custom()
    ld, li = _link_custom(cfg)
    doms, ips = list(sd) + list(ld), list(si) + list(li)
    for raw in (cfg.get("wl_domains") or []):
        v, _ = norm_domain(raw)
        if v:
            doms.append(v)
    for raw in (cfg.get("wl_ips") or []):
        v, _ = norm_ip(raw)
        if v:
            ips.append(v)
    return list(dict.fromkeys(doms)), list(dict.fromkeys(ips))

# ── 手动放行规则（菜单 4，2027-01-01 仓库主人规格，同家宽分流三类）────────────
# 优先级最高、永远生效：「不放行」只关作者名单与自定义名单链接，管不到手动添加的
# 域名/IP、geosite、geoip。类别来自 bgpeer/rules（geo/<kind>/<类别>.srs，sing-box
# 远程 rule_set，24h 自动更新 + 每天 02:55 刷新/菜单 5 立即更新，同既有规则集）。
# tag 用 cnblk-manual- 前缀：清理只认 cnblk-，家宽的 home-geo- 不会被误删，反之亦然。
GEO_ALIAS = {"claude": "anthropic"}   # rules 仓库没有 claude 类别，claude.ai 在 anthropic 里（同家宽）

def _norm_geo(kind, s):
    """类别名输入 → 规范化类别（小写、去 geosite:/geoip: 前缀、别名映射）或 None。
       返回 (类别, 别名说明)；只查写法，存在与否另行校验（同家宽 _home_norm_geo）。"""
    s = (s or "").strip().lower()
    for p in ("geosite:", "geoip:"):
        if s.startswith(p):
            s = s[len(p):]
    if not re.fullmatch(r"[a-z0-9][a-z0-9!_-]*", s):
        return None, ""
    if s in GEO_ALIAS:
        return GEO_ALIAS[s], f"{s} 对应 {GEO_ALIAS[s]} 类别"
    return s, ""

def _geo_check(kind, cat):
    """校验类别在 bgpeer/rules 里存在：HEAD 探 srs（jsDelivr 优先、raw 回退）。
       True=存在；False=两源都 404 确认不存在/写错；None=网络问题暂时校验不了。
       只有确认存在才让添加——写错的类别注入远程 rule_set 会让 sing-box 起不来。"""
    codes = []
    for base in (RULES_CDN, RULES_RAW):
        c = _http_code(f"{base}/{kind}/{cat}.srs")
        codes.append(c)
        if c == "200":
            return True
    return False if all(c == "404" for c in codes) else None

def _manual_geo(cfg):
    """手动添加的 geosite/geoip 类别（规范化去重）。不受 wl_mode 影响，永远放行。"""
    out = []
    for kind in ("geosite", "geoip"):
        cats = []
        for raw in (cfg.get(f"wl_{kind}") or []):
            v, _ = _norm_geo(kind, raw)
            if v and v not in cats:
                cats.append(v)
        out.append(cats)
    return out[0], out[1]

def _parse_batch(text):
    """批量输入拆分：逗号/中文逗号/分号/空格分隔，去空保序（同家宽）。"""
    out = []
    for tok in re.split(r"[,，;；\s]+", (text or "").strip()):
        if tok and tok not in out:
            out.append(tok)
    return out

_LINK_CACHE = {}                                          # url -> (tags, domains, ips)，避免一次运行里重复拉

def _parse_remote_list(txt):
    """从远端名单文件里提取 (tags, domains, ips)。
       ⚠ 只做【解析】，绝不执行远端文件——用 ast.parse 取字面量，拿不到再退回
         bash 数组 / 纯文本。远端内容一律当数据看待，逐条校验后才使用。
       支持三种写法：
         ① Python 列表（推荐，即本脚本同款样板）：
              WHITELIST_TAGS / CN_WHITELIST = ["bilibili", ...]
              ALLOW_DOMAINS = ["example.com", ...]
              ALLOW_IPS     = ["1.2.3.4", ...]
         ② bash 数组：WHITELIST_TAGS=(...)   （兼容 whitelist-inject.sh）
         ③ 纯文本：每行一个 tag，# 开头为注释"""
    tags, doms, ips = [], [], []
    got = False
    try:
        for node in ast.parse(txt).body:                  # ast.parse 只解析不执行
            if not isinstance(node, ast.Assign):
                continue
            for tgt in node.targets:
                name = getattr(tgt, "id", "")
                if name not in ("WHITELIST_TAGS", "CN_WHITELIST", "ALLOW_DOMAINS", "ALLOW_IPS"):
                    continue
                try:
                    val = ast.literal_eval(node.value)    # 只认字面量，函数调用等一律取不到
                except Exception:
                    continue
                if not isinstance(val, (list, tuple)):
                    continue
                got = True
                items = [str(x) for x in val]
                if name in ("WHITELIST_TAGS", "CN_WHITELIST"):
                    tags += items
                elif name == "ALLOW_DOMAINS":
                    doms += items
                else:
                    ips += items
    except (SyntaxError, ValueError):
        pass                                              # 不是 Python 文件，往下退
    if not got:
        m = re.search(r"WHITELIST_TAGS=\(([^)]*)\)", txt, re.S)
        if m:                                             # bash 数组（whitelist-inject.sh）
            tags = re.findall(r'[A-Za-z0-9!_.\-]+', m.group(1)); got = True
    if not got:
        for ln in txt.splitlines():                       # 纯文本：每行一个 tag
            ln = ln.strip()
            if ln and not ln.startswith("#"):
                tags.append(ln.split()[0])
    return tags, doms, ips

# 自定义链接常被贴成「网页」地址——GitHub 文件页 / gist 页面，拉下来是一整页 HTML。
# 换成对应的原始文件链接（前面带了镜像前缀的也认，前缀保留）；和 xy-installer 的 tpl_raw_url 同一套：
#   github.com/<o>/<r>/blob/<ref>/<path>[?plain=1][#L10] → raw.githubusercontent.com/<o>/<r>/<ref>/<path>
#   gist.github.com/<user>/<id>                         → gist.githubusercontent.com/<user>/<id>/raw
_GH_BLOB_RE = re.compile(r"https://github\.com/([^/\s]+)/([^/\s]+)/blob/([^?#\s]+)")
_GIST_PAGE_RE = re.compile(r"https://gist\.github\.com/([^/\s]+)/([0-9A-Fa-f]+)/?(?:[?#]\S*)?$")

def raw_link(url):
    """GitHub 文件页 / gist 页面链接换成原始文件链接；其它原样返回。"""
    u = (url or "").strip()
    m = _GH_BLOB_RE.search(u)
    if m:
        o, r, rest = m.groups()
        return u[:m.start()] + f"https://raw.githubusercontent.com/{o}/{r}/{rest}"
    m = _GIST_PAGE_RE.search(u)
    if m:
        return u[:m.start()] + f"https://gist.githubusercontent.com/{m.group(1)}/{m.group(2)}/raw"
    return u

def _link_data(cfg):
    """拉取并解析自定义链接，返回校验后的 (tags, domains, ips)。失败返回 None。
       页面链接先换成原始文件链接（老版本存下的也照样能用）。"""
    url = raw_link(cfg.get("wl_url"))
    if not url:
        return None
    if url in _LINK_CACHE:
        return _LINK_CACHE[url]
    try:
        txt = fetch_url(url)
    except Exception as e:
        print("  拉取自定义名单失败:", e); return None
    raw_t, raw_d, raw_i = _parse_remote_list(txt)
    tags = []
    for t in raw_t:
        # 远端内容只当 tag 用，字符集收紧到规则集名允许的范围，防止混入奇怪内容
        if re.fullmatch(r"[A-Za-z0-9!_.\-]+", t):
            tags.append(t)
        else:
            print(f"  跳过非法 tag: {t!r}")
    doms, ips = [], []
    for r in raw_d:
        v, why = norm_domain(r)
        if v: doms.append(v)
        else: print(f"  跳过链接里的域名 {r!r}：{why}")
    for r in raw_i:
        v, why = norm_ip(r)
        if v: ips.append(v)
        else: print(f"  跳过链接里的 IP {r!r}：{why}")
    _LINK_CACHE[url] = (tags, doms, ips)
    return _LINK_CACHE[url]

def _whitelist_tags(cfg):
    """取白名单 tag 列表：作者名单 / 自定义名单（链接里的 tag 部分）。"""
    mode = cfg.get("wl_mode", "none")
    if mode == "none":
        return []
    if mode == "custom":
        if not (cfg.get("wl_url") or "").strip():
            print("  未设置自定义放行名单链接，改用作者名单。"); return list(CN_WHITELIST)
        d = _link_data(cfg)
        if d is None:
            print("  改用作者名单。"); return list(CN_WHITELIST)
        return d[0]
    return list(CN_WHITELIST)

# ── xray 侧注入（2027-01-01 仓库主人：「给xray补上」）────────────────────────
# 以前 cn-block 只注入 sing-box，xray 入站（reality 那几个）的中国流量不拦，屏蔽只有
# 一半有用。xray 没有 srs：routing 的 geosite:/geoip: 引用 + Loyalsoldier dat。
# 放行规则与 sing-box 同一套数据（手动永远放行 → 作者/自定义名单 → CN 拦），
# 规则带 ruleTag cnblk- 前缀，清理只认它：家宽（outboundTag home-egress*）、
# BT（protocol bittorrent）规则不误删。插入位置在 BT 规则之后、其余规则之前，
# 优先级 BT > cn-block > 家宽 > 直出（家宽 apply 插入时同样跳过 cnblk- 规则）。
def _is_cnblk_xr_rule(r):
    return isinstance(r, dict) and str(r.get("ruleTag", "")).startswith("cnblk-")

def _dat_download(kind):
    """下载一份 dat 到 XRAY_DIR（先下临时文件、验大小再替换，失败保留旧的）。
       返回 (是否成功, 内容是否变化)。同家宽 _home_dat_download，两边共用同一份文件。"""
    path = f"{XRAY_DIR}/{kind}.dat"
    tmp = path + ".new"
    try:
        os.makedirs(XRAY_DIR, exist_ok=True)
        data = None
        for u in _mirrors(DAT_URLS[kind]):
            try:
                req = urllib.request.Request(u, headers={"User-Agent": HTTP_UA})
                data = urllib.request.urlopen(req, timeout=60).read()
                break
            except Exception:
                data = None
        if not data or len(data) <= 100000:
            raise RuntimeError("下载到的 dat 太小，不像真的")
        old = open(path, "rb").read() if os.path.exists(path) else b""
        changed = hashlib.sha256(data).hexdigest() != hashlib.sha256(old).hexdigest()
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
        return True, changed
    except Exception as e:
        try: os.remove(tmp)
        except OSError: pass
        print(f"  ⚠ {kind}.dat 下载失败（{str(e).splitlines()[-1][:80]}），保留旧的")
        return False, False

def _ensure_dat(kinds):
    """确保 XRAY_DIR 里有 dat（缺了下载、超过 7 天尝试刷新、失败保留旧的），并确保
       xray unit 带 XRAY_LOCATION_ASSET 指到 XRAY_DIR（老机器 unit 没有这行、就地补）。
       返回 dat 是否齐全（不齐 xray 侧 geo 引用降级，sing-box 侧不受影响）。"""
    ok = True
    for kind in kinds:
        path = f"{XRAY_DIR}/{kind}.dat"
        fresh = os.path.exists(path) and os.path.getsize(path) > 100000 \
            and time.time() - os.path.getmtime(path) < 7 * 86400
        if fresh:
            continue
        done, _changed = _dat_download(kind)
        if not done and not (os.path.exists(path) and os.path.getsize(path) > 100000):
            ok = False
    unit = "/etc/systemd/system/xray.service"
    try:
        txt = open(unit, encoding="utf-8").read()
        if "XRAY_LOCATION_ASSET" not in txt and "[Service]" in txt:
            txt = txt.replace("[Service]\n",
                              f"[Service]\nEnvironment=XRAY_LOCATION_ASSET={XRAY_DIR}\n", 1)
            open(unit, "w", encoding="utf-8").write(txt)
            sh("systemctl daemon-reload", check=False)
    except OSError:
        pass
    return ok

def _xr_check(path):
    """xray run -test -c 校验（xray 无 check 子命令）。内核太旧不认校验命令按通过处理，
       避免误伤（同 xy-installer core_check）。"""
    r = subprocess.run(f"{XRAY_BIN} run -test -c {path}", shell=True, text=True,
                       capture_output=True)
    msg = (r.stderr or r.stdout).strip()
    if r.returncode and re.search(r"unknown command|unknown flag|Run '.*help'", msg):
        return True
    return r.returncode == 0

def _xr_cn_rules(data, direct_tag, block_tag, geo_allow=True, geo_block=True):
    """xray 版 CN 屏蔽规则（顺序同 sing-box）：手动放行 → 作者/自定义名单 → CN 拦。
       geo_allow=False 时不写手动/名单的 geosite:/geoip: 引用（类别不在 dat 里的降级）；
       geo_block=False 时一条都不写（dat 不齐：没有拦截、字面放行是空壳，还会让
       配置看着像已屏蔽；旧 cnblk 规则一并撤掉，免得 dat 没了下次重启起不来）。"""
    if not geo_block:
        return []
    rules = []
    dom_entries = [f"domain:{d}" for d in data["doms"]]
    ip_entries = list(data["ips"])
    if geo_allow:
        dom_entries += [f"geosite:{c}" for c in data["m_geosite"]]
        ip_entries += [f"geoip:{c}" for c in data["m_geoip"]]
    if dom_entries:
        rules.append({"type": "field", "ruleTag": "cnblk-manual-domain",
                      "domain": dom_entries, "outboundTag": direct_tag})
    if ip_entries:
        rules.append({"type": "field", "ruleTag": "cnblk-manual-ip",
                      "ip": ip_entries, "outboundTag": direct_tag})
    if geo_allow and data["wl_tags"]:
        rules.append({"type": "field", "ruleTag": "cnblk-wl",
                      "domain": [f"geosite:{t}" for t in data["wl_tags"]],
                      "outboundTag": direct_tag})
    if geo_block:
        rules.append({"type": "field", "ruleTag": "cnblk-cn-site",
                      "domain": ["geosite:geolocation-cn"], "outboundTag": block_tag})
        rules.append({"type": "field", "ruleTag": "cnblk-cn-ip",
                      "ip": ["geoip:cn"], "outboundTag": block_tag})
    return rules

def _xr_candidate(conf, data, geo_allow=True, geo_block=True):
    """把 xray 配置变换成注入 cn-block 后的目标态（纯函数，测试直接喂 dict）。
       先剥旧 cnblk- 规则，插入 BT 规则之后、其余（家宽等）规则之前。"""
    import copy
    new = copy.deepcopy(conf)
    obs = new.get("outbounds") or []
    direct_tag = block_tag = ""
    for o in obs:
        if o.get("protocol") == "freedom" and not direct_tag:
            o.setdefault("tag", "direct"); direct_tag = o["tag"]
        if o.get("protocol") == "blackhole" and not block_tag:
            o.setdefault("tag", "block"); block_tag = o["tag"]
    if not direct_tag:
        obs.append({"protocol": "freedom", "tag": "direct"}); direct_tag = "direct"
    if not block_tag:
        obs.append({"protocol": "blackhole", "tag": "block"}); block_tag = "block"
    new["outbounds"] = obs
    routing = new.get("routing") if isinstance(new.get("routing"), dict) else {}
    rules = [r for r in routing.get("rules") or [] if not _is_cnblk_xr_rule(r)]
    inj = _xr_cn_rules(data, direct_tag, block_tag, geo_allow, geo_block)
    at = 0
    while at < len(rules) and "bittorrent" in (rules[at].get("protocol") or []):
        at += 1
    rules[at:at] = inj
    if rules:
        routing["rules"] = rules
        new["routing"] = routing
    elif routing:
        routing.pop("rules", None)
        if routing:
            new["routing"] = routing
        else:
            new.pop("routing", None)
    return new

def _xr_write_restart(xr_cfg, conf, backup):
    """写 xray 配置并重启、确认真的起来；起不来回滚 backup 再重启。返回成没成。"""
    _write_json(xr_cfg, conf)
    sh("systemctl restart xray", check=False)
    for _ in range(10):
        time.sleep(1)
        if sh("systemctl is-active xray", check=False) == "active":
            return True
    _write_json(xr_cfg, backup)
    sh("systemctl restart xray", check=False)
    print("  注入后 xray 未能启动，已回滚到屏蔽前配置（节点照常可用）。")
    return False

def _apply_xray(data):
    """把 CN 屏蔽 + 放行注入 xray。无 xray 配置返回 None（没装这个核，不算失败）；
       dat 不齐/类别不在 dat 里逐级降级（去放行 geo 引用 → 去全部 geo 引用），
       校验不过绝不写坏配置；sing-box 侧不受影响。"""
    xr_cfg = f"{XRAY_DIR}/config.json"
    if not os.path.exists(xr_cfg):
        return None
    try:
        conf = json.load(open(xr_cfg))
    except Exception as e:
        print("读取 xray 配置失败:", e); return False
    backup = json.loads(json.dumps(conf))
    dat_ok = _ensure_dat(["geosite", "geoip"])
    tiers = [(True, True), (False, True), (False, False)] if dat_ok else [(False, False)]
    tmp = xr_cfg + ".cnblk-new.json"
    chosen = None
    for geo_allow, geo_block in tiers:
        cand = _xr_candidate(conf, data, geo_allow, geo_block)
        if json.dumps(cand, sort_keys=True) == json.dumps(conf, sort_keys=True):
            chosen = (cand, geo_allow, geo_block)
            break
        _write_json(tmp, cand)
        if _xr_check(tmp):
            chosen = (cand, geo_allow, geo_block)
            break
    try: os.remove(tmp)
    except OSError: pass
    if chosen is None:
        print("  ⚠ xray 侧屏蔽注入校验未过，未改动 xray 配置（sing-box 侧照常）。")
        return False
    cand, geo_allow, geo_block = chosen
    if not geo_block:
        print("  ⚠ xray 的 dat 不齐，xray 侧中国屏蔽暂未生效（sing-box 侧照常）；"
              "网络恢复后菜单 5 立即更新或等每天自动刷新会补上。")
    elif not geo_allow and (data["m_geosite"] or data["m_geoip"] or data["wl_tags"]):
        print("  ⚠ xray 侧 geosite/geoip 放行未生效（类别不在 dat 里），"
              "字面域名/IP 放行与 CN 拦截照常，sing-box 侧全部照常。")
    if json.dumps(cand, sort_keys=True) == json.dumps(conf, sort_keys=True):
        return geo_block
    return _xr_write_restart(xr_cfg, cand, backup) and geo_block

def _remove_xray():
    """撤掉 xray 里的 cnblk- 规则（关屏蔽/卸载时）。无配置/无规则返回 True；
       写完校验 + 重启确认，起不来回滚。家宽/BT 规则不动。"""
    xr_cfg = f"{XRAY_DIR}/config.json"
    if not os.path.exists(xr_cfg):
        return True
    try:
        conf = json.load(open(xr_cfg))
    except Exception as e:
        print("处理 xray 配置失败:", e); return False
    routing = conf.get("routing") if isinstance(conf.get("routing"), dict) else {}
    if not any(_is_cnblk_xr_rule(r) for r in routing.get("rules") or []):
        return True
    backup = json.loads(json.dumps(conf))
    routing["rules"] = [r for r in routing.get("rules") or [] if not _is_cnblk_xr_rule(r)]
    if not routing["rules"]:
        routing.pop("rules", None)
    if routing:
        conf["routing"] = routing
    else:
        conf.pop("routing", None)
    tmp = xr_cfg + ".cnblk-new.json"
    _write_json(tmp, conf)
    ok = _xr_check(tmp)
    try: os.remove(tmp)
    except OSError: pass
    if not ok:
        print("  xray 配置校验失败，未改动 xray 侧屏蔽规则。")
        return False
    return _xr_write_restart(xr_cfg, conf, backup)

def _dat_refresh():
    """每天刷新时顺手刷 xray 的 dat：xray 配置里有 cnblk 规则才刷，超 7 天才下、
       内容变了才重启 xray（同家宽 dat 节奏；两边共用同一份文件，谁先刷谁受益）。"""
    xr_cfg = f"{XRAY_DIR}/config.json"
    if not os.path.exists(xr_cfg):
        return
    try:
        conf = json.load(open(xr_cfg))
    except Exception:
        return
    if not any(_is_cnblk_xr_rule(r) for r in (conf.get("routing") or {}).get("rules", [])):
        return
    changed = False
    for kind in ("geosite", "geoip"):
        path = f"{XRAY_DIR}/{kind}.dat"
        fresh = os.path.exists(path) and os.path.getsize(path) > 100000 \
            and time.time() - os.path.getmtime(path) < 7 * 86400
        if fresh:
            continue
        done, ch = _dat_download(kind)
        changed = changed or (done and ch)
    _ensure_dat([])                                     # 顺手补 unit 的 XRAY_LOCATION_ASSET
    if changed:
        sh("systemctl restart xray", check=False)
        print(time.strftime("%F %T"), "xray 的 dat 已更新并重启生效")

def _cnblk_data(cfg, probe=True):
    """两核共用的放行数据：手动域名/IP、手动 geosite/geoip 类别、作者/自定义名单 tag。
       probe 时先探 srs 是否存在（sing-box 远程 rule_set 用；不存在的类别/tag 两核一起跳过，
       语义一致）。返回 (data, manual_refs, wl_refs, cn_site_url, cn_ip_url)，
       manual_refs/wl_refs 是 sing-box 规则集 tag，data 里是类别名本身。"""
    manual_refs, m_geosite, m_geoip = [], [], []
    gs, gi = _manual_geo(cfg)
    for kind, cats, keep in (("geosite", gs, m_geosite), ("geoip", gi, m_geoip)):
        for cat in cats:
            if probe and not _rule_url(f"{kind}/{cat}.srs"):
                print(f"    跳过手动放行 {kind}:{cat}（该规则集不存在）")
                continue
            keep.append(cat)
            manual_refs.append(f"cnblk-manual-{kind}-{cat}")
    wl_refs, wl_tags = [], []
    print("  预检白名单规则集…")
    for t in _whitelist_tags(cfg):
        if probe and not _rule_url(f"geosite/{t}.srs"):
            print(f"    跳过 {t}（该规则集不存在）")
            continue
        wl_tags.append(t)
        wl_refs.append("cnblk-wl-" + t)
    wl_doms, wl_ips = _wl_custom(cfg)
    data = {"doms": wl_doms, "ips": wl_ips, "m_geosite": m_geosite,
            "m_geoip": m_geoip, "wl_tags": wl_tags}
    return data, manual_refs, wl_refs

def _apply_singbox(cfg, data, manual_refs, wl_refs):
    """把 CN 屏蔽 + 白名单放行注入 sing-box 并重启（失败回滚）。无配置返回 None。"""
    sb_cfg = f"{SB_DIR}/config.json"
    if not os.path.exists(sb_cfg):
        return None
    try:
        conf = json.load(open(sb_cfg))
    except Exception as e:
        print("读取 sing-box 配置失败:", e); return False
    backup = json.loads(json.dumps(conf))                # 深拷贝，校验失败时回滚

    # 直连出站需有 tag（白名单命中后 detour 到它放行）
    obs = conf.get("outbounds") or [{"type": "direct"}]
    direct_tag = ""
    for o in obs:
        if o.get("type") == "direct":
            o.setdefault("tag", "direct"); direct_tag = o["tag"]; break
    if not direct_tag:
        obs.append({"type": "direct", "tag": "direct"}); direct_tag = "direct"
    conf["outbounds"] = obs

    route = conf.get("route") or {}
    # 清掉本脚本上次注入的规则集/规则（cnblk- 前缀），保留其它
    rsets = [r for r in route.get("rule_set", []) if not str(r.get("tag", "")).startswith("cnblk-")]
    keep_rules = [r for r in route.get("rules", []) if not _is_cnblk_rule(r)]

    # 手动放行规则（菜单 4）：优先级最高、永远生效，不受「不放行」档位影响
    # （不放行只关作者名单与自定义名单链接）。geosite/geoip 类别走远程 srs，
    # tag cnblk-manual- 前缀，清理只认 cnblk-，家宽 home-geo- 不动。
    for kind, cats in (("geosite", data["m_geosite"]), ("geoip", data["m_geoip"])):
        for cat in cats:
            url = _rule_url(f"{kind}/{cat}.srs")
            if url:
                rsets.append({"type": "remote", "tag": f"cnblk-manual-{kind}-{cat}",
                              "format": "binary", "url": url,
                              "download_detour": direct_tag, "update_interval": "24h"})
    for t in data["wl_tags"]:
        url = _rule_url(f"geosite/{t}.srs")
        if url:
            rsets.append({"type": "remote", "tag": "cnblk-wl-" + t, "format": "binary",
                          "url": url, "download_detour": direct_tag,
                          "update_interval": "24h"})
    cn_site = _rule_url("geosite/geolocation-cn.srs")   # 全部 CN 域名
    cn_ip   = _rule_url("geoip/cn.srs")                 # 全部 CN IP
    if not cn_site or not cn_ip:                         # 只有确认 404 才会走到这（正常不会）
        print("CN 核心规则集不存在，sing-box 侧无法屏蔽。未改动配置。")
        return False
    rsets.append({"type": "remote", "tag": "cnblk-cn-site", "format": "binary", "url": cn_site,
                  "download_detour": direct_tag, "update_interval": "24h"})
    rsets.append({"type": "remote", "tag": "cnblk-cn-ip", "format": "binary", "url": cn_ip,
                  "download_detour": direct_tag, "update_interval": "24h"})

    # 单条放行（域名/IP）：inline rule_set，域名与 IP 必须拆成两条 headless 规则——
    # 同一条规则里不同字段是 AND 关系，写一起就变成「既要域名匹配又要 IP 匹配」永不命中。
    # 空数组会被 sing-box 判为非法配置，所以没有条目时整个跳过、不注入空壳。
    wl_doms, wl_ips = data["doms"], data["ips"]
    custom_ref = ""
    if wl_doms or wl_ips:
        hr = []
        if wl_doms:
            # 后缀匹配：含该域名及其全部子域。点边界语义是 sing-box 自身保证的，不是本脚本凑的——
            # 对过 sing-box 1.12 / 1.14 / main 的源码：inline rule_set 的 domain_suffix
            # 走 domain.NewMatcher(..., generateLegacy=false)，后缀按「根标签」记，命中要求
            # 点边界：example.com 只命中自身和子域，badexample.com 不命中（拿 sing 的
            # matcher 逻辑对过一遍，也确认 generateLegacy 那条路 sing-box 自己没调）。
            # 所以别在前面加「.」——带点的后缀只命中子域，裸域名本身就放行不到了；
            # 也别换成 domain（那只命中裸域名，子域丢了）。
            hr.append({"domain_suffix": wl_doms})        # 后缀匹配：含该域名及其全部子域
        if wl_ips:
            hr.append({"ip_cidr": wl_ips})
        custom_ref = "cnblk-wl-custom"
        rsets.append({"type": "inline", "tag": custom_ref, "rules": hr})

    # 规则顺序：手动放行（域名/IP + geosite/geoip，最高、永远生效）
    #           → 作者/自定义名单放行 → CN 域名拦 → CN IP 拦 → 原有其它规则
    inj = []
    if manual_refs or custom_ref:
        inj.append({"rule_set": manual_refs + ([custom_ref] if custom_ref else []),
                    "outbound": direct_tag})
    if wl_refs:
        inj.append({"rule_set": wl_refs, "outbound": direct_tag})
    inj.append({"rule_set": "cnblk-cn-site", "action": "reject"})
    inj.append({"rule_set": "cnblk-cn-ip", "action": "reject"})

    route["rule_set"] = rsets
    route["rules"] = inj + keep_rules
    conf["route"] = route
    # 远程 rule_set 建议开 cache_file 持久化（否则每次重启都重新拉、且 sing-box 会告警）
    exp = conf.get("experimental") or {}
    cf = exp.get("cache_file") or {}
    cf["enabled"] = True; cf.setdefault("path", f"{SB_DIR}/cache.db")
    exp["cache_file"] = cf; conf["experimental"] = exp
    _write_json(sb_cfg, conf)

    r = subprocess.run(f"{SB_BIN} check -c {sb_cfg}", shell=True, text=True, capture_output=True)
    if r.returncode:
        _write_json(sb_cfg, backup)
        print("注入后 sing-box 配置校验失败，已回滚未生效：\n" + (r.stderr or r.stdout).strip())
        return False
    sh("systemctl restart sing-box", check=False)
    # 确认真的起来了；万一注入后起不来（比如规则集这会儿全拉不到），回滚到屏蔽前配置，
    # 绝不影响原本能用的节点
    active = False
    for _ in range(10):
        time.sleep(1)
        if sh("systemctl is-active sing-box", check=False) == "active":
            active = True; break
    if not active:
        _write_json(sb_cfg, backup)
        sh("systemctl restart sing-box", check=False)
        print("注入后 sing-box 未能启动，已回滚到屏蔽前配置（节点照常可用）。"
              "可能是规则集暂时全拉不到，稍后再试。")
        return False
    return True

def apply_cn_block(cfg=None):
    """把 CN 屏蔽 + 白名单放行注入 sing-box / xray 两核并重启（失败各自回滚）。
       放行规则两核共用同一套（手动永远放行、不放行只关作者/自定义名单）；
       菜单 11 开关一处控制两核。任一核成功即算开启，另一核失败/降级屏上说明。"""
    sb_cfg = f"{SB_DIR}/config.json"
    xr_cfg = f"{XRAY_DIR}/config.json"
    if not os.path.exists(sb_cfg) and not os.path.exists(xr_cfg):
        print("没检测到 sing-box / xray 配置，请先在主脚本『1.安装』。"); return False
    cfg = cfg or cnblock_load()
    data, manual_refs, wl_refs = _cnblk_data(cfg)
    sb_ok = _apply_singbox(cfg, data, manual_refs, wl_refs)
    xr_ok = _apply_xray(data)
    done = [n for n, ok in (("sing-box", sb_ok), ("xray", xr_ok)) if ok]
    if not done:
        cfg["enabled"] = _any_cnblk_present()
        cnblock_save(cfg)
        return False
    cfg["enabled"] = True; cnblock_save(cfg)             # 状态先落盘：即便重启掐断 SSH，状态也已正确
    cfg["wl_sig"] = _wl_sig(cfg); cnblock_save(cfg)     # 记下这次注入的放行名单，凌晨比对用
    setup_cron()                                        # 每天北京 02:55 定点更新（开关在菜单 5）
    extra = ""
    if data["doms"] or data["ips"] or manual_refs:
        extra = (f"，手动放行 {len(data['doms'])} 域名 + {len(data['ips'])} IP"
                 f" + {len(manual_refs)} 组 geosite/geoip")
    wl_txt = f"放行白名单 {len(wl_refs)} 组" if wl_refs else "不放行白名单"
    print(f"\n✓ 已开启屏蔽中国域名/IP（{' + '.join(done)}）：{wl_txt}{extra}，"
          "其余 CN 域名+IP 一律拦截。")
    return True

def _any_cnblk_present():
    """任一核配置里还有 cnblk 规则（apply 全失败时对齐 enabled 显示，不误导）。"""
    try:
        conf = json.load(open(f"{SB_DIR}/config.json"))
        if any(str(r.get("tag", "")).startswith("cnblk-")
               for r in (conf.get("route") or {}).get("rule_set", [])):
            return True
    except Exception:
        pass
    try:
        conf = json.load(open(f"{XRAY_DIR}/config.json"))
        if any(_is_cnblk_xr_rule(r)
               for r in (conf.get("routing") or {}).get("rules", [])):
            return True
    except Exception:
        pass
    return False

def _sb_check(sb_cfg):
    """sing-box check -c：写坏的配置别重启，直接放回。返回 True=通过。"""
    r = subprocess.run(f"{SB_BIN} check -c {sb_cfg}", shell=True, text=True, capture_output=True)
    if r.returncode:
        print("  配置校验失败，未改动：\n" + (r.stderr or r.stdout).strip())
        return False
    return True

def remove_cn_block(silent=False, keep_cfg=False, confirm=True):
    """移除本脚本注入的 CN 屏蔽/白名单规则，恢复不拦截。
       keep_cfg：只是关掉（菜单 1）——放行名单选的哪种、自定义链接、单条放行的域名 / IP、自动更新开关都留着，
       再开照旧带上。以前关一下就把整个状态文件删了：自己一条条加的放行全没了，再开变成「不放行」
       （文档写的却是「未开启则先存着、开启时自动带上」）。卸载（菜单 6 / remove）才连状态一起清。
       彻底卸载前先明确确认（默认否；问不到人——没终端、读不到输入——也当作否，不动）；
       菜单 6 自己已经问过、命令行 `remove --yes`（没人守着的卸载）传 confirm=False，别问两遍。
       写完先过 sing-box check、重启后确认真的起来了，不过就把原配置放回、状态和定时任务都不动。
       返回成没成。"""
    if not keep_cfg and confirm:
        ui_tip("卸载会清掉屏蔽规则，自定义链接和单条放行也一起删；只想先关掉选 1")
        try:
            ok = _ask("  确定卸载? [y/N]: ").lower() in ("y", "yes")
        except Exception:
            ok = False
        if not ok:
            if not silent:
                print("  已取消，未改动。")
            return False
    sb_cfg = f"{SB_DIR}/config.json"
    backup = None
    if os.path.exists(sb_cfg):
        try:
            conf = json.load(open(sb_cfg))
            backup = json.loads(json.dumps(conf))        # 校验 / 重启不过就放回，不把能用的配置写坏
            route = conf.get("route") or {}
            route["rule_set"] = [r for r in route.get("rule_set", []) if not str(r.get("tag", "")).startswith("cnblk-")]
            route["rules"] = [r for r in route.get("rules", []) if not _is_cnblk_rule(r)]
            for k in ("rule_set", "rules"):                 # 清空的键不留着
                if not route.get(k):
                    route.pop(k, None)
            if route:                                       # route 里还有 final 等其它键 → 保留
                conf["route"] = route
            else:
                conf.pop("route", None)
            _write_json(sb_cfg, conf)
            if not _sb_check(sb_cfg):
                _write_json(sb_cfg, backup)
                return False
            sh("systemctl restart sing-box", check=False)
            active = False
            for _ in range(10):
                time.sleep(1)
                if sh("systemctl is-active sing-box", check=False) == "active":
                    active = True; break
            if not active:
                _write_json(sb_cfg, backup)
                sh("systemctl restart sing-box", check=False)
                print("  卸载后 sing-box 未能启动，已恢复原配置。")
                return False
        except Exception as e:
            if backup is not None:                       # 写完配置之后才出的错：先放回，再报
                try: _write_json(sb_cfg, backup)
                except Exception: pass
            print("处理配置失败:", e)
            return False
    if not _remove_xray():                                # xray 侧 cnblk- 规则一并清（家宽/BT 不动）
        return False
    remove_cron()                                         # 一并撤掉每日刷新的定时任务
    if keep_cfg:
        cfg = cnblock_load()                              # 趁 enabled 还在读：没选过名单的老装机定成「作者名单」存下来
        cfg["enabled"] = False                            # 关着：重装不自动注入、凌晨不刷新
        for k in ("rs_hash", "wl_sig"):                   # 指纹是「上次注入」的，关了就作废
            cfg.pop(k, None)
        cnblock_save(cfg)
        if not silent:
            print("  ✔ 已关闭屏蔽（放行名单留着，再开照旧）")
        return True
    try: os.remove(CNBLOCK_FILE)                          # 卸载即清状态，之后重装不会再自动注入
    except OSError: pass
    if not silent:
        print("已卸载屏蔽，恢复为不拦截 CN。")
    return True

def _cache_path():
    try:
        conf = json.load(open(f"{SB_DIR}/config.json"))
        return conf.get("experimental", {}).get("cache_file", {}).get("path") or f"{SB_DIR}/cache.db"
    except Exception:
        return f"{SB_DIR}/cache.db"

def bj_cron_lines(hh, mm, cmd, day=None):
    """北京时间 hh:mm（day 给了 = 每月那一号）→ /etc/cron.d 里的行。

    为什么不能只换算一次：Debian/Ubuntu 的 cron 不认 CRON_TZ，只能按本机时区写；而美国、欧洲、
    澳洲这些地方有夏令时，同一个北京时刻在本机冬天和夏天差一小时（洛杉矶冬 11:00 / 夏 12:00），
    只按装的那天算，换季后就整整偏一小时，还可能撞上别的凌晨任务。
    所以按今年 1 月和 7 月各算一次，两个本机时刻都写；每行前面用北京时间再核对一次
    （TZ=CST-8 是 POSIX 写法，不依赖 tzdata），只有对的那行真跑。没有夏令时的时区只有一行。
    每月任务：本机日期可能跟北京差一天，所以日期字段写 *、改由核对里的「几号」把关。"""
    import datetime
    bj = datetime.timezone(datetime.timedelta(hours=8))
    y = datetime.date.today().year
    times = []
    for mon in (1, 7):
        t = datetime.datetime(y, mon, 15, hh, mm, tzinfo=bj).astimezone()
        if (t.hour, t.minute) not in times:
            times.append((t.hour, t.minute))
    fmt, want = ("\\%d\\%H", f"{day:02d}{hh:02d}") if day else ("\\%H", f"{hh:02d}")
    guard = f'[ "$(TZ=CST-8 date +{fmt})" = "{want}" ] && '
    return [f"{m} {h} * * * root {guard}{cmd}" for h, m in times], times


# ── 凌晨任务排队（bgpeer-jobq）────────────────────────────────────────────────
# 仓库主人：「如果有影响就在后面排队，如果要等服务器重启了排队的就自动跟上进行继续做」。
# 凌晨这几条（cn-block 刷新会重启 sing-box、nginx 升级会重启 nginx、内核更新会重启 sing-box/xray、
# AdGuard 更新会重启 AdGuard、三大配置自动更新）一律先交给 bgpeer-jobq：一个跑完再跑下一个，按登记顺序；记录落硬盘，
# 重启打断的、没轮到的，开机由 bgpeer-jobq.service 接着跑。xy-installer / cn-block / net-optimize / media-stack /
# adguard-dns 各带一份【一模一样】的（谁先装谁写，内容相同就不重写；测试会核对五份一致）。
JOBQ_BIN  = "/usr/local/sbin/bgpeer-jobq"
JOBQ_UNIT = "/etc/systemd/system/bgpeer-jobq.service"
JOBQ_SH = r"""#!/bin/bash
# bgpeer-jobq —— 凌晨定时任务排队器（nodekit 生成，五个脚本各带一份同样的，勿手改）
#   bgpeer-jobq run <任务名> '<命令>'   登记 → 排队 → 前面的跑完再跑（同名任务已在排/在跑就不重复登记）
#   bgpeer-jobq resume                  开机时调：上次重启打断的、还没轮到的，按原先顺序接着跑
#   bgpeer-jobq list                    看队列
# 记录落在硬盘（不是 /run），断电重启也丢不了；登记超过 12 小时还没跑上的丢掉，免得白天冒出凌晨的活。
Q=${BGPEER_JOBQ_DIR:-/var/lib/bgpeer-jobq}
LOCK=${BGPEER_JOBQ_LOCK:-/run/bgpeer-jobq.lock}
LOG=${BGPEER_JOBQ_LOG:-/var/log/bgpeer-jobq.log}
MAX_AGE=${BGPEER_JOBQ_MAX_AGE:-43200}
JOB_TIMEOUT=${BGPEER_JOBQ_TIMEOUT:-14400}   # 4 小时：Emby 每日对齐自己就给了 3 小时
BOOT_WAIT=${BGPEER_JOBQ_BOOT_WAIT:-60}
mkdir -p "$Q" && chmod 700 "$Q"
log() { echo "$(date '+%F %T') $*" >> "$LOG"; }

queued() {   # 同名任务是否已在排 / 在跑
  local f
  for f in "$Q"/*.job "$Q"/*.run; do
    [ -e "$f" ] && [ "$(head -n1 "$f")" = "$1" ] && return 0
  done
  return 1
}

drain() {    # 拿到锁的那个把整条队按登记顺序跑完；没拿到的等着（= 排队）
  exec 9>"$LOCK"
  flock 9
  local f id cmd t0 rc
  while :; do
    f=$(ls -1 "$Q"/*.job 2>/dev/null | sort | head -n1)
    [ -n "$f" ] || break
    id=$(sed -n 1p "$f"); cmd=$(sed -n 2p "$f")
    if [ $(( $(date +%s) - $(stat -c %Y "$f") )) -gt "$MAX_AGE" ]; then
      log "$id 登记超过 $((MAX_AGE / 3600)) 小时没跑上，丢弃"; rm -f "$f"; continue
    fi
    mv "$f" "${f%.job}.run"                 # 正在跑：这时重启，开机会接着跑它
    t0=$(date +%s); log "$id 开始"
    timeout "$JOB_TIMEOUT" bash -c "$cmd" 9>&-   # 9>&-：锁别漏给任务起的进程，不然锁永远放不掉
    rc=$?
    rm -f "${f%.job}.run"; log "$id 结束 rc=$rc 用时 $(( $(date +%s) - t0 ))s"
  done
  exec 9>&-
}

case "$1" in
  run)
    [ -n "$2" ] && [ -n "$3" ] || { echo "用法: $0 run <任务名> '<命令>'" >&2; exit 2; }
    if queued "$2"; then log "$2 已在队列里，不重复登记"; exit 0; fi
    tmp=$(mktemp "$Q/.new.XXXXXX")
    printf '%s\n%s\n' "$2" "$3" > "$tmp"
    mv "$tmp" "$Q/$(date +%s%N)-$2.job"
    if ! flock -n "$LOCK" true 2>/dev/null; then log "$2 排队：前面还有任务在跑"; fi
    drain
    ;;
  resume)
    n=0
    for f in "$Q"/*.run; do [ -e "$f" ] && mv "$f" "${f%.run}.job" && n=$((n + 1)); done
    m=$(ls -1 "$Q"/*.job 2>/dev/null | wc -l)
    [ "$m" -gt 0 ] || exit 0
    log "开机续跑：被重启打断 $n 个，共 $m 个待跑；等 ${BOOT_WAIT}s 让网络和服务先起来"
    sleep "$BOOT_WAIT"
    drain
    ;;
  list)
    for f in "$Q"/*.job "$Q"/*.run; do
      [ -e "$f" ] && echo "$(basename "$f")  $(sed -n 2p "$f")"
    done
    ;;
  *) echo "用法: $0 run <任务名> '<命令>' | resume | list" >&2; exit 2 ;;
esac
"""
JOBQ_UNIT_TXT = ("[Unit]\nDescription=bgpeer 凌晨任务排队：开机接着跑被重启打断 / 还没轮到的\n"
                 "Wants=network-online.target\nAfter=network-online.target sing-box.service xray.service nginx.service\n"
                 "[Service]\nType=simple\nExecStart=" + JOBQ_BIN + " resume\n"
                 "[Install]\nWantedBy=multi-user.target\n")


def ensure_jobq():
    """装 / 更新排队器和开机续跑服务。内容没变什么都不做。装不上返回 False（调用方退回直接跑）。"""
    try:
        changed = False
        for path, txt, mode in ((JOBQ_BIN, JOBQ_SH, 0o755), (JOBQ_UNIT, JOBQ_UNIT_TXT, 0o644)):
            try:
                same = open(path).read() == txt
            except OSError:
                same = False
            if not same:
                # 写临时文件再换名：排队器可能正在跑（bash 是边跑边读脚本的），原地改写会把它读花
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path + ".new", "w") as f:
                    f.write(txt)
                os.chmod(path + ".new", mode)
                os.replace(path + ".new", path)
                changed = True
            os.chmod(path, mode)
        if changed:
            subprocess.run("systemctl daemon-reload; systemctl enable bgpeer-jobq.service",
                           shell=True, capture_output=True)
        return True
    except OSError:
        return False


def jobq_wrap(job, cmd):
    """把一条命令包成「交给排队器」：排队器不在（被别的卸载删了）就直接跑，至少不丢任务。"""
    import shlex
    return f"if [ -x {JOBQ_BIN} ]; then {JOBQ_BIN} run {job} {shlex.quote(cmd)}; else {cmd}; fi"


def bj_job_lines(hh, mm, job, cmd, day=None):
    """北京时间定时任务的 cron 行：时间换算 + 到点核对（见 bj_cron_lines）+ 交给排队器。"""
    ensure_jobq()
    return bj_cron_lines(hh, mm, jobq_wrap(job, cmd), day=day)


def jobq_cleanup_if_unused():
    """卸载时调：/etc/cron.d 里已经没有任务用排队器了，才把它和开机服务、队列一起撤掉。
       （网络优化是独立模块，卸代理主体时它的 nginx 月度升级还在用排队器，那就留着。）"""
    try:
        for n in os.listdir("/etc/cron.d"):
            try:
                if JOBQ_BIN in open(os.path.join("/etc/cron.d", n)).read():
                    return False
            except OSError:
                pass
    except OSError:
        pass
    subprocess.run("systemctl disable bgpeer-jobq.service", shell=True, capture_output=True)
    for p in (JOBQ_BIN, JOBQ_UNIT):
        try:
            os.remove(p)
        except OSError:
            pass
    shutil.rmtree("/var/lib/bgpeer-jobq", ignore_errors=True)
    try:
        os.remove("/var/log/bgpeer-jobq.log")
    except OSError:
        pass
    subprocess.run("systemctl daemon-reload", shell=True, capture_output=True)
    return True


def auto_on(cfg=None):
    """每天自动更新开着没有（默认开）。"""
    return (cfg or cnblock_load()).get("auto", True) is not False

def setup_cron():
    """装 / 撤每日定点更新的 cron：北京时间 02:55（时区 / 夏令时换算见 bj_cron_lines），按菜单 5 的开关。幂等。"""
    if not auto_on():
        remove_cron(); return
    try:
        if os.path.abspath(__file__) != SELF_PATH:      # 确保 cron 调的本地副本存在
            os.makedirs(BGP_DIR, exist_ok=True)
            import shutil; shutil.copy(os.path.abspath(__file__), SELF_PATH)
        lines, times = bj_job_lines(*REFRESH_AT, "cnblock", f"python3 {SELF_PATH} refresh >> {CRON_LOG} 2>&1")
        txt = (f"# bgpeer 屏蔽规则集每日刷新（北京时间 {REFRESH_AT[0]:02d}:{REFRESH_AT[1]:02d} = 本机 "
               f"{' / '.join(f'{h:02d}:{m:02d}' for h, m in times)}，到点核对北京钟点，进排队器）\n"
               "SHELL=/bin/bash\n"
               "PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin\n"
               + "".join(l + "\n" for l in lines))
        try:
            if open(CRON_FILE).read() == txt:
                return
        except OSError:
            pass
        open(CRON_FILE, "w").write(txt); os.chmod(CRON_FILE, 0o644)
    except OSError as e:
        print("  安装定时任务失败（不影响屏蔽，仅少了每日刷新）:", e)

def remove_cron():
    try: os.remove(CRON_FILE)
    except OSError: pass

def _cnblk_remote_sets():
    """配置里本脚本注入的远程规则集 {tag: url}（sing-box 拉的就是这几个地址）。"""
    try:
        conf = json.load(open(f"{SB_DIR}/config.json"))
    except Exception:
        return {}
    return {r["tag"]: r["url"] for r in (conf.get("route") or {}).get("rule_set", [])
            if str(r.get("tag", "")).startswith("cnblk-") and r.get("type") == "remote" and r.get("url")}

def _rs_hashes(sets):
    """把这几个规则集按 sing-box 用的同一个地址拉一遍，算 sha256。任何一个拉不下来返回 None。"""
    import hashlib
    out = {}
    for tag, url in sorted(sets.items()):
        data = None
        for rd in range(2):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": HTTP_UA})
                data = urllib.request.urlopen(req, timeout=30).read()
                break
            except Exception:
                time.sleep(2 * (rd + 1))
        if not data:
            return None
        out[tag] = hashlib.sha256(data).hexdigest()
    return out

def _wl_sig(cfg):
    """放行名单（规则集组 + 单条域名 / IP）的指纹。自定义链接这会儿拉不到返回 None——
       拉不到时 _whitelist_tags 会退回作者名单，凌晨要是照着它重注入，等于悄悄把名单换了，所以宁可这次不动。"""
    import hashlib
    if cfg.get("wl_mode") == "custom" and (cfg.get("wl_url") or "").strip() and _link_data(cfg) is None:
        return None
    tags = _whitelist_tags(cfg)
    doms, ips = _wl_custom(cfg)
    geosite, geoip = _manual_geo(cfg)
    return hashlib.sha256(json.dumps([tags, doms, ips, geosite, geoip]).encode()).hexdigest()

def _vt(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or ""))

def _remote_ver(text):
    m = re.search(r'^VERSION\s*=\s*"([^"]+)"', text, re.M)
    return m.group(1) if m else ""

def _fetch_raw_bytes(url):
    """只认 raw（jsDelivr 缓存可能是旧的），带时间戳破缓存；拿不到返回 None。"""
    try:
        sep = "&" if "?" in url else "?"
        req = urllib.request.Request(f"{url}{sep}_t={int(time.time())}", headers={"User-Agent": HTTP_UA})
        return urllib.request.urlopen(req, timeout=20).read()
    except Exception:
        return None

def _self_update_copy():
    """凌晨更新前先把 cron 调的本地副本换成仓库最新版（作者名单写在脚本里，不换就一直是老名单）。
       照抄 net-optimize.py 的 auto_update：【只升不降 + SHA256SUMS 校验】，两项不过都不换——
       以前只 compile() + 含 `def refresh` 就以 root 身份 os.execve，拉到被篡改 / 半截的照样执行。
       校验用的 SHA256SUMS 只认 raw；拿不到、里面没有 cn-block.py 条目、对不上，三种都直接跳过
       （fail-closed：宁可不更新，也不上没验过的代码）。
       注意：SHA256SUMS 目前只有 net-optimize.py 一条，发布端要在
       .github/workflows/sha256sums.yml 里把它改成 `sha256sum net-optimize.py cn-block.py > SHA256SUMS`
       （触发路径也加上 cn-block.py），补上条目之前这里每次都会跳过。
       菜单 20 关了脚本自动更新（selfupdate.off）就不换。换上了返回 True，调用方重新执行新版。"""
    if os.environ.get("CNBLK_FRESH") or os.path.exists(SELFUPD_OFF):
        return False
    if os.path.abspath(__file__) != os.path.abspath(SELF_PATH):
        return False
    data = _fetch_raw_bytes(SELF_URL)
    if not data:
        return False
    try:
        body = data.decode()       # 严格解码：写盘的是 body，验的是 data，两边必须是一个东西
    except UnicodeDecodeError:
        return False
    # 只升不降：raw 被限流(429) / 镜像缓存旧副本时，拉到的版本号 ≤ 正在跑的就不动
    newv = _remote_ver(body)
    if newv and _vt(newv) <= _vt(VERSION):
        return False
    sums = _fetch_raw_bytes(SELF_SHA256SUMS_URL)
    if not sums:
        print("  自更新跳过：拿不到 SHA256SUMS，没校验就不换")
        return False
    expected = ""
    for line in sums.decode(errors="replace").splitlines():
        if re.search(r"(^|\s)cn-block\.py$", line.strip()):
            expected = line.split()[0]
            break
    if not expected:
        print("  自更新跳过：SHA256SUMS 里没有 cn-block.py 条目，没校验就不换")
        return False
    if hashlib.sha256(data).hexdigest() != expected:
        print("  自更新拒绝：远程 cn-block.py SHA256 对不上（可能被篡改，或镜像缓存未同步），不换")
        return False
    try:
        compile(body, SELF_PATH, "exec")
    except SyntaxError:
        return False
    if "def refresh" not in body or body == open(SELF_PATH).read():
        return False
    with open(SELF_PATH + ".new", "w") as f:
        f.write(body)
    os.replace(SELF_PATH + ".new", SELF_PATH)
    return True

def refresh():
    """每天 02:55 的自动更新（菜单 5 → 2 可关）：屏蔽规则 + 放行名单一起，【有变化】才动、才重启 sing-box；
       起不来就回滚，绝不因更新把节点搞挂。cron 调用。

       【放行名单一起更新】仓库主人 11/01：「可不可以把屏蔽规则和放行规则一起更新」。以前凌晨只比规则集，
       作者名单（写在脚本里）、自定义链接里的名单改了，要手动点「立即更新」才生效。现在先把本地副本换成最新版
       （作者名单随它走），再比放行名单指纹（apply 时记在 cnblock.json 的 wl_sig）：变了就照「立即更新」
       整套重注入；自定义链接拉不到 → 名单这次不动，只比规则集。

       【没变化不重启】仓库主人：「03:00 那个改成规则有变化才重启吧」。以前每晚都重启一次 sing-box，
       凌晨挂着的连接都断几秒；而 geoip/cn 一个月只变十来天、域名那份更少。先按 sing-box 用的同一批地址
       拉一遍算指纹，跟上次成功刷新时记的比：一样就什么都不做；拉不下来也不重启（sing-box 自己每 24 小时
       也会更新这几个规则集，不会因为这一晚没刷就过期）。第一次（还没记过指纹）照旧刷一次。
       【回滚是缓存 + 配置一起】规则集变了要重启那一轮：重启前把 cache.db 和 config.json 都备下来，
       起不来就两个一起放回、再确认 sing-box 真的起来了；以前只备缓存，配置丢了没法放回。"""
    cfg = cnblock_load()
    if not cfg.get("enabled"):
        return
    if not auto_on(cfg):                                # 关了还被调到（老 cron 没撤干净）：撤掉、不动
        remove_cron(); return
    if _self_update_copy():                             # 换上了新版 → 用新版从头跑这一轮
        env = dict(os.environ, CNBLK_FRESH="1")
        os.execve(sys.executable, [sys.executable, SELF_PATH, "refresh"], env)
    setup_cron()                                        # 顺手对齐 cron（老装机按装的那天换算、改过时区）
    _dat_refresh()                                      # xray 侧 dat 超 7 天刷新，变了才重启 xray
    sig = _wl_sig(cfg)
    if sig is None:
        print(time.strftime("%F %T"), "自定义放行名单链接拉不到，名单这次不动")
    elif sig != cfg.get("wl_sig"):
        print(time.strftime("%F %T"), "放行名单有变化，重新注入")
        if update_now():
            new = _rs_hashes(_cnblk_remote_sets())
            if new:
                cfg = cnblock_load(); cfg["rs_hash"] = new; cnblock_save(cfg)
        return
    sets = _cnblk_remote_sets()
    new = _rs_hashes(sets) if sets else None
    if new is None:
        print(time.strftime("%F %T"), "规则集拉不下来，这次不重启（sing-box 自己每 24 小时也会更新）")
        return
    if cnblock_load().get("rs_hash") == new:
        print(time.strftime("%F %T"), "规则集没有变化，不重启 sing-box")
        return
    cache = _cache_path(); bak = cache + ".bak"
    if os.path.exists(cache):
        try: os.replace(cache, bak)
        except OSError: bak = None
    else:
        bak = None
    # 配置也一起备份：以前只备缓存，配置没备——重启起不来时只回滚缓存，配置丢了没法放回。
    # 只是放内存里，不落 .bak 文件，成功了什么都不用清。
    sb_cfg = f"{SB_DIR}/config.json"
    try:
        cfg_bak = open(sb_cfg, "rb").read()
    except OSError:
        cfg_bak = None
    sh("systemctl restart sing-box", check=False)
    active = False
    for _ in range(15):
        time.sleep(1)
        if sh("systemctl is-active sing-box", check=False) == "active":
            active = True; break
    if not active:                                      # 起不来 → 缓存 + 配置一起回滚，再确认一次
        restored = []
        if bak:
            try: os.replace(bak, cache); restored.append("缓存")
            except OSError: pass
        if cfg_bak is not None:
            try:
                with open(sb_cfg, "wb") as f:
                    f.write(cfg_bak)
                restored.append("配置")
            except OSError:
                pass
        sh("systemctl restart sing-box", check=False)
        back = False
        for _ in range(15):
            time.sleep(1)
            if sh("systemctl is-active sing-box", check=False) == "active":
                back = True; break
        if back:
            print(time.strftime("%F %T"), "刷新后 sing-box 未启动，已回滚" + (" + ".join(restored) if restored else "（无可回滚）"))
        else:
            print(time.strftime("%F %T"), "刷新后 sing-box 未启动，回滚后仍未启动，请检查 systemctl status sing-box")
        return
    if bak and os.path.exists(bak):
        try: os.remove(bak)
        except OSError: pass
    cfg = cnblock_load(); cfg["rs_hash"] = new; cnblock_save(cfg)   # 起来了才记，没起来下次还会再试
    print(time.strftime("%F %T"), "规则集有变化，已刷新（sing-box 重启一次）")

def update_now():
    """立即更新：重新拉取最新放行名单 + 规则集并即时生效，不必等每天 02:55 的自动更新。返回成没成。
       覆盖两种改动——① 改了放行名单(作者名单随最新 cn-block.py、自定义名单从链接实时拉)
       → 重新注入；② 改了 rules 仓库里的规则集数据(.srs) → 清 sing-box 缓存强制重拉。
       沿用 apply 的校验/回滚：失败则退回原本能用的状态，绝不把节点搞挂。"""
    cfg = cnblock_load()
    if not cfg.get("enabled"):
        print("  屏蔽还没开启——先选 1 开启，开启时本来就是按最新名单注入的。")
        return False
    # 备份并清掉规则集缓存，逼 sing-box 重启时重新拉最新 srs（拉不到可回滚，不影响节点）
    cache = _cache_path(); baks = []
    for p in (cache, cache + "-wal", cache + "-shm"):
        if os.path.exists(p):
            try: os.replace(p, p + ".bak"); baks.append(p)
            except OSError: pass
    print("  重新拉取最新放行名单 + 规则集…")
    ok = apply_cn_block(cfg)                              # 重读名单 + 重注入 + 重启（自带校验/回滚）
    for p in baks:                                        # 成功→丢弃旧缓存备份；失败→还原，保住原本能用的缓存
        try:
            if ok: os.remove(p + ".bak")
            else:  os.replace(p + ".bak", p)
        except OSError:
            pass
    if ok:
        print("  ✓ 已按最新放行名单 + 规则集刷新生效。")
    else:
        print("  更新未生效（多半规则集临时拉不到），已保持原状，稍后再试。")
    return ok

def _manual_add_domains(cfg, s):
    """添加域名/IP（逗号批量）：重复/不合法跳过并提示。返回新增条数。"""
    R, G, N = "\033[1;31m", "\033[1;32m", "\033[0m"
    sd, si = _script_custom()
    added = 0
    for raw in _parse_batch(s):
        kind, val = parse_wl_entry(raw)
        if not kind:
            print(f"    {R}跳过 {raw!r}{N}：{val}"); continue
        if val in (sd if kind == "domain" else si):
            print(f"    脚本内置里已有，跳过：{val}"); continue
        key = "wl_domains" if kind == "domain" else "wl_ips"
        lst = list(cfg.get(key) or [])
        if val in lst:
            print(f"    已存在，跳过：{val}"); continue
        lst.append(val); cfg[key] = lst; added += 1
        print(f"    {G}已添加{N} [{'域名' if kind=='domain' else 'IP'}] {val}")
    return added

def _manual_add_geo(cfg, kind, s):
    """添加 geosite/geoip 类别（逗号批量）：先校验类别在 bgpeer/rules 里存在，
       写错/不存在/暂时校验不了都提示并忽略该条，不让配置挂。返回新增条数。"""
    R, G, N = "\033[1;31m", "\033[1;32m", "\033[0m"
    key = f"wl_{kind}"
    lst = list(cfg.get(key) or [])
    added = 0
    for raw in _parse_batch(s):
        cat, note = _norm_geo(kind, raw)
        if not cat:
            print(f"    {R}忽略 {raw!r}{N}：类别名不合法"); continue
        if cat in lst:
            print(f"    已存在，跳过：{kind}:{cat}"); continue
        exists = _geo_check(kind, cat)
        if exists is False:
            print(f"    {R}忽略 {raw!r}{N}：{kind} 里没有 {cat} 类别（写错了？）"); continue
        if exists is None:
            print(f"    {R}忽略 {raw!r}{N}：暂时校验不了 {kind}:{cat}（网络问题），稍后再加"); continue
        lst.append(cat); added += 1
        print(f"    {G}已添加{N} {kind}:{cat}" + (f"（{note}）" if note else ""))
    if added:
        cfg[key] = lst
    return added

def _manual_delete_menu():
    """删除已添加规则：按类列出、逐个删（逗号批量序号，a=该类全部）。"""
    R, N = "\033[1;31m", "\033[0m"
    while True:
        cfg = cnblock_load()
        geosite, geoip = _manual_geo(cfg)
        doms = list(cfg.get("wl_domains") or [])
        ips = list(cfg.get("wl_ips") or [])
        ui_title("删除已添加规则")
        ui_items([(1, "域名/IP", f"{len(doms)} 域名 + {len(ips)} IP"),
                  (2, "geosite", f"{len(geosite)} 组"),
                  (3, "geoip", f"{len(geoip)} 组"),
                  (0, "返回", None)])
        c = _ask("选择: ").strip()
        if c in ("0", ""):
            return
        if c == "1":
            items = [("域名", d) for d in doms] + [("IP", i) for i in ips]
        elif c == "2":
            items = [("geosite", g) for g in geosite]
        elif c == "3":
            items = [("geoip", g) for g in geoip]
        else:
            continue
        if not items:
            print("  （这一类还没添加）"); continue
        for n, (kind, v) in enumerate(items, 1):
            print(_hl("1;36", f"[{n}] ") + f"[{kind}] " + _hl("94", v))
        s = _ask("  删除哪几条(逗号分隔如 1,3；a=全部；回车取消): ").strip().lower()
        if not s:
            continue
        if s in ("a", "all"):
            idxs = list(range(len(items)))
        else:
            idxs = []
            for p in s.replace("，", ",").split(","):
                p = p.strip()
                if p.isdigit() and 1 <= int(p) <= len(items):
                    idxs.append(int(p) - 1)
                elif p:
                    print(f"    {R}忽略无效序号 {p!r}{N}")
            if not idxs:
                continue
        gone = [items[i] for i in sorted(set(idxs))]
        if c == "1":
            cfg["wl_domains"] = [d for d in doms if ("域名", d) not in gone]
            cfg["wl_ips"] = [i for i in ips if ("IP", i) not in gone]
        elif c == "2":
            cfg["wl_geosite"] = [g for g in geosite if ("geosite", g) not in gone]
        else:
            cfg["wl_geoip"] = [g for g in geoip if ("geoip", g) not in gone]
        cnblock_save(cfg)
        for kind, v in gone:
            print(f"    已删除 [{kind}] {v}")
        if cfg.get("enabled"):
            apply_cn_block(cfg)

def custom_allow_menu():
    """手动放行规则（菜单 4）：1 域名/IP｜2 geosite｜3 geoip｜4 删除已添加规则｜0 返回。
       优先级最高、永远生效：「不放行」只关作者名单与自定义名单链接，管不到这里。"""
    while True:
        cfg = cnblock_load()
        sd, si = _script_custom()                        # 脚本写死的：菜单里删不掉
        doms = list(cfg.get("wl_domains") or [])
        ips = list(cfg.get("wl_ips") or [])
        geosite, geoip = _manual_geo(cfg)
        ui_title("放行规则（手动添加，优先于不放行）")
        if sd or si:
            print(_hl("1;33", "▸ 脚本内置（这里删不掉）"))
            for v in sd: print(f"  [域名] {v}")
            for v in si: print(f"  [IP]   {v}")
            print()
        print(_hl("1;33", "▸ 本机添加"))
        for v in doms: print(f"  [域名] {v}")
        for v in ips: print(f"  [IP]   {v}")
        for v in geosite: print(f"  [geosite] {v}")
        for v in geoip: print(f"  [geoip] {v}")
        if not (doms or ips or geosite or geoip):
            print(_hl("2", "（还没添加）"))
        ui_line()
        ui_items([(1, "域名/IP", f"{len(doms)} 域名 + {len(ips)} IP"),
                  (2, "geosite", f"{len(geosite)} 组"),
                  (3, "geoip", f"{len(geoip)} 组"),
                  (4, "删除已添加规则", None),
                  (0, "返回", None)])
        ui_tip("手动规则永远放行，「不放行」只关作者名单和自定义链接；域名按后缀匹配含子域")
        c = _ask("选择: ").strip()
        # 直接贴域名/IP 也认（同老菜单：容易以为在这儿直接输）
        pre = ""
        if c not in ("", "0", "1", "2", "3", "4") and re.search(r"[.:]", c):
            pre, c = c, "1"
        added = 0
        if c == "1":
            s = pre or _ask("  输入域名或IP(可逗号分隔，如 baidu.com,1.2.3.4,10.0.0.0/8): ").strip()
            if s:
                added = _manual_add_domains(cfg, s)
        elif c in ("2", "3"):
            kind = "geosite" if c == "2" else "geoip"
            hint = "openai,claude" if kind == "geosite" else "us,hk"
            s = _ask(f"  输入 {kind} 类别(可逗号分隔，如 {hint}): ").strip()
            if s:
                added = _manual_add_geo(cfg, kind, s)
        elif c == "4":
            _manual_delete_menu()
            continue
        elif c in ("0", ""):
            return
        if added:
            cnblock_save(cfg)
            if cfg.get("enabled"):
                apply_cn_block(cfg)                      # 已开启则立即生效
            else:
                print("    （当前未开启屏蔽，已保存；开启时会自动带上）")

def rule_update_menu():
    """5 规则更新：立即更新 / 每天自动更新开关（屏蔽规则 + 放行名单一起）。"""
    while True:
        cfg = cnblock_load()
        on = auto_on(cfg)
        at = f"{REFRESH_AT[0]:02d}:{REFRESH_AT[1]:02d}"
        ui_title("规则更新")
        ui_items([(1, "立即更新", None),
                  (2, "自动更新", _hl("1;32", f"开（每天 {at}）") if on else "关"),
                  (0, "返回", None)])
        c = _ask("选择: ").strip()
        if c == "1":
            update_now()
        elif c == "2":
            if on:
                ui_tip("关了以后屏蔽规则和放行名单不再每天自动更新")
                if _ask("  确定关闭? [y/N]: ").lower() not in ("y", "yes"):
                    continue
                cfg["auto"] = False; cnblock_save(cfg); remove_cron()
                print("  ✔ 自动更新已关")
            else:
                cfg["auto"] = True; cnblock_save(cfg)
                if cfg.get("enabled"):
                    setup_cron()
                print(f"  ✔ 自动更新已开（每天 {at}）")
        elif c in ("0", ""):
            return

def menu():
    while True:
        cfg = cnblock_load()
        on = cfg.get("enabled")
        wl = {"author": "作者名单", "custom": "自定义名单", "none": "不放行"}.get(cfg.get("wl_mode", "none"), "不放行")
        _d, _i = _wl_custom(cfg)
        _gs, _gi = _manual_geo(cfg)
        # 3 自定义放行名单脚本链接：规则集 + 单条域名/IP，可抄样板改；5 规则更新：立即更新 + 每天 02:55 自动更新开关
        ui_title("屏蔽中国域名和 IP")
        ui_url("自定义放行名单链接", cfg.get("wl_url") or "", "94")
        ui_line()
        ui_items([(1, "屏蔽中国域名和 IP", _hl("1;32", "已开（再选可关闭）") if on else "未开"),
                  (2, "放行白名单", wl),
                  (3, "自定义放行名单链接", None),
                  (4, "放行规则（手动添加，优先于不放行）",
                   f"{len(_d)} 域名 + {len(_i)} IP + {len(_gs) + len(_gi)} 组 geosite/geoip"
                   if (_d or _i or _gs or _gi) else None),
                  (5, "规则更新", None),
                  (6, "卸载（清掉屏蔽规则）", None),
                  (0, "退出", None)])
        c = _ask("选择: ").strip()
        if c == "1":
            if on:
                if _ask("  已开启，关闭屏蔽? [y/N]: ").lower() in ("y", "yes"):
                    remove_cn_block(keep_cfg=True)       # 只关：放行名单、自定义链接、单条放行都留着
            else:
                apply_cn_block(cfg)
        elif c == "2":
            print()
            ui_items([(1, "作者名单", None), (2, "自定义名单", None), (3, "不放行", None), (0, "返回", None)])
            ui_tip("不放行只关作者名单和自定义链接；菜单 4 手动添加的规则永远放行")
            s = _ask("选择: ").strip()
            if s == "1":   cfg["wl_mode"] = "author"
            elif s == "2": cfg["wl_mode"] = "custom"
            elif s == "3": cfg["wl_mode"] = "none"
            else:          continue
            cnblock_save(cfg)
            print("    已设为", {"author": "作者名单", "custom": "自定义名单", "none": "不放行"}[cfg["wl_mode"]])
            if cfg.get("enabled"): apply_cn_block(cfg)    # 已开启则立即用新名单重注入
        elif c == "3":
            cur = (cfg.get("wl_url") or "").strip()
            if cur:                                      # 加过了：先显示当前链接，问要不要换
                print(f"  已添加过自定义放行名单链接：{cur}")
                if _ask("  是否更换? [y/N]: ").lower() not in ("y", "yes"):
                    continue                             # n 返回菜单，不动原链接
            print("  样板可直接抄走改：https://github.com/bgpeer/nodekit/blob/main/whitelist-template.py")
            print("  支持 WHITELIST_TAGS / ALLOW_DOMAINS / ALLOW_IPS 三个列表；也兼容纯文本 tag 列表、whitelist-inject.sh")
            url0 = _ask("  自定义放行名单链接(GitHub 文件页 / raw / gist 都行): ").strip()
            url = raw_link(url0)
            if url:
                cfg["wl_url"] = url; cfg["wl_mode"] = "custom"; cnblock_save(cfg)
                if url != url0:
                    print(f"  网页链接已换成原始文件链接：{url}")
                print("  已保存，并切到自定义名单。")
                if cfg.get("enabled"): apply_cn_block(cfg)
        elif c == "4":
            custom_allow_menu()
        elif c == "5":
            rule_update_menu()
        elif c == "6":
            # 会让数据没掉的操作：一行说清后果 + 默认否（CLAUDE.md 第四节）。以前一按就卸，连确认都没有
            ui_tip("卸载会清掉屏蔽规则，自定义链接和单条放行也一起删；只想先关掉选 1")
            if _ask("  确定卸载? [y/N]: ").lower() in ("y", "yes"):
                remove_cn_block(confirm=False)           # 上面已经问过，这里别问两遍
        elif c in ("0", ""):
            return

def main():
    act = sys.argv[1] if len(sys.argv) > 1 else ""
    if act == "apply":                                   # 主脚本重装后调用：仅在已开启时重注入
        if cnblock_load().get("enabled"):
            apply_cn_block()
    elif act == "refresh":                               # cron 每天 02:55 调用：屏蔽规则 + 放行名单一起更新
        refresh()
    elif act == "remove":
        # 没人守着的卸载（比如全部卸载）用 `remove --yes` 免确认；直接敲 remove 会先问一句，默认否
        remove_cn_block(confirm="--yes" not in sys.argv[1:])
    else:
        menu()

if __name__ == "__main__":
    main()
