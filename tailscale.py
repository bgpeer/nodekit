#!/usr/bin/env python3
# tailscale.py —— 一键装 Tailscale、进 tailnet（多台机器一个虚拟内网）
# 独立文件，nodekit 主脚本(xy-installer.py)通过子进程调用：
#   python3 tailscale.py            交互菜单（安装 / 加入网络 / 状态 / 退出登录 / 卸载 / 出口节点 / 保存 Auth Key / 写入三大配置开关 / 设置出口节点）
#   python3 tailscale.py remove --yes     菜单 21 那边调：整套撤干净
#
# 定位：Tailscale 是中心协调的 mesh VPN（WireGuard 底子）：装客户端、登同一个
#   账号，机器之间就用 100.64.0.0/10 的内网 IP 互访，不用开端口、不用自己搭服务器。
#   跟 EasyTier 的区别：EasyTier 去中心化、自己定网络名和密钥；Tailscale 要一个
#   账号（Google / GitHub 之类登录），节点归这个账号的 tailnet 管。
#   - 登录只有两种：交互式浏览器登录（tailscale up 给链接），或 auth key
#     （控制台 设置 → 钥匙 生成）。Tailscale 没有账号密码登录，别加密码框。
#   - auth key 填一次就存起来：加入网络成功后自动存进 /etc/bgpeer/tailscale.key
#     （0600，只存 key 本身），主脚本生成三份配置时自动调用，不用每次重填；
#     7 号「保存 Auth Key」是给已加入的老机器补存的。粘贴时可见输入（仓库主人要求：
#     不回显看不见、不知道粘没粘上），读到只印长度（"已输入 N 位"），绝不把 key 本身
#     印出来；传给 tailscale 用 --auth-key=file: 指向一张 0600 的临时文件，跑完立刻删；
#     不记日志、不进进程命令行（ps 看不到）。只有可重复用的 key（生成时勾了 Reusable）
#     才值得存，一次性的加入时就花掉了；脚本从 key 本身看不出是不是可重复用，存的时候提醒一句。
#   - 写入三大配置有个开关（8 号）：默认开着，重生成就带上；关了就从三份配置里拿掉，
#     key 本身留着，下次想加回来再开就行，不用重新粘。开关状态存在
#     /etc/bgpeer/tailscale-sub.flag（0600，写 on/off；没有=开，1.0.5 存了 key 的
#     老机器升级上来也不丢节点），退出登录 / 卸载时跟 key 一起清掉。切完马上调主脚本
#     ts-refresh 重生成三份配置，不是只改标志等 03:20；主脚本找不着、重生成失败，
#     开关就拨回去，免得标志和配置对不上。
#   - 节点自己的身份（/var/lib/tailscale）是 tailscaled 自己管的；本脚本只在
#     /etc/bgpeer/tailscale.conf（0600）记已加入的本机 IP、主机名和出口节点开关
#     （不含 key），退出登录 / 卸载时连 key 文件一起删。
#   - 出口节点默认开：加入网络成功就顺手开（先开 IP 转发、再 tailscale up
#     --advertise-exit-node），不用再单独跑 6；开不起来只报一声，不影响加入，
#     6 号开关留着，能关也能再开。光 advertise 还不够，控制台里要批一下
#     （设备管理 → 这台机器 → Edit route settings → 勾 Use as exit node →
#     保存），手机再在 App 里选它当出口。
#   - sing-box 的 exit_node 只认 IP 或 MagicDNS 名，不认 mihomo 那种 auto:any：
#     本机已加入且出口节点开着时，生成配置用本机 100.x IP；聚合机这种没加进网络
#     的机器没有本机 IP，靠 9 号「设置出口节点」手动填一次（IP 或 MagicDNS 名，
#     存进 /etc/bgpeer/tailscale-exit-node，0600），填了就优先用它。不用先加进
#     网络也能设——存的是给配置用的，跟 7 号存 key 一个道理；退出登录 / 卸载时
#     跟 key、开关一起清掉。
import os, re, sys, json, shlex, socket, shutil, subprocess, urllib.request, time

VERSION = "1.0.7"                         # 脚本版本号：改了只动最后一位（跟 net-optimize.py 一个规矩）；
                                          # ensure_remote_script 靠它认新旧，不升不降。
BGP_DIR = "/etc/bgpeer"
TS_CONF = BGP_DIR + "/tailscale.conf"     # 已加入的本机 IP / 主机名 / 出口节点开关（0600，不含 key）
TS_KEY_FILE = BGP_DIR + "/tailscale.key"   # 存着的 auth key（0600，只存 key 本身）：生成三份配置时自动调用
TS_SUB_FLAG = BGP_DIR + "/tailscale-sub.flag"   # 写入三大配置的开关（0600，写 on/off；没有=开）
TS_EXIT_NODE_FILE = BGP_DIR + "/tailscale-exit-node"   # 存着的出口节点（0600，写 IP 或 MagicDNS 名）：sing-box 的 exit_node 用（9 号写）
TS_SYSCTL = "/etc/sysctl.d/99-tailscale.conf"   # 出口节点要开转发：持久化写这里
TS_KEY_TMP = "/tmp/.ts-authkey"           # 传 key 用的临时文件（0600，用完立刻删）
TS_INSTALL_URL = "https://tailscale.com/install.sh"   # 官方安装脚本

HTTP_UA = "curl/8.5.0"                    # 出网一律用中性 UA，不报家门

# 跟 xy-installer.py / adguard-dns.py 同一套（菜单 18 是子进程跑本文件，主脚本那份管不到这里）
# 【菜单编号统一高亮】（独占一行的「  3. xx」和并排的「1. a   2. b」都算）仓库主人：「像这种被选项数字 0-20 可以做成高亮的吗，包括里面的选项数字，所有的只要是被选项
# 数字都变成高亮……跟下面的 bgpeer 一样的颜色」。不去改几十处菜单代码：屏幕上每一行「行首空格 + 1~2 位数字 + 点 +
# 空格」的，数字那段换成 bgpeer 同色（粗体绿 1;32）。只在直接印到终端时上色 —— 进日志 / 管道 / 测试的照旧是纯文本。
import builtins as _builtins
import sys as _sys
_MENU_NUM_RE = re.compile(r"(^[ \t]*|(?<=  ))(\d{1,2}\.)(?=\s)", re.M)   # 行首的，或并排的（前面两个空格）


_MENU_SEEN = set() # 这一屏印出来的编号；问「请选择」时打的是这里面的，才回头染绿（见 _ask_paint）


def _menu_num_paint(m):
    _MENU_SEEN.add(m.group(2)[:-1])
    return f"{m.group(1)}\033[1;32m{m.group(2)}\033[0m"


def _ask_paint(prompt_shown, v, seen):
    """打完回车之后：打的是菜单上有的编号 → 把这一行重印一遍、数字染成同色；菜单上没有的照旧普通颜色。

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

def ui_warn(text):
    """会让东西没掉的操作：红色粗体单独一行说清后果（CLAUDE.md 第四节）。"""
    print("  " + _hl("1;31", f"⚠ {text}"))

def ui_kv(label, value):
    print(f"  {_hl('36', label + '：')}{value}")


def sh(cmd, check=False):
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

def _ask_default(prompt, default, note=""):
    """带默认值的一问：回车就用默认的。note 是补充说明，放进同一对括号里。"""
    tail = f"回车用 {default}" if not note else f"{note}，回车用 {default}"
    v = _ask(f"{prompt}（{tail}）: ")
    return v or default

def _fetch(url, timeout=20):
    """GET 一个 URL，返回 bytes；失败返回 None。"""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": HTTP_UA})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except Exception:
        return None


# ── 状态读取 ──────────────────────────────────────────────────────────────────
def _sh_rc(cmd):
    """跑一条命令，返回 (returncode, stdout)。sh() 只回 stdout、吞 returncode，
       拿 IP / 判登录这类「没输出就是没成」的判断得看 rc。"""
    r = subprocess.run(cmd, shell=True, text=True, capture_output=True)
    return r.returncode, r.stdout.strip()

def _installed():
    return shutil.which("tailscale") is not None

def _version():
    """tailscale version 第一行（"tailscale version 1.x.x …"）；没装返回 ""。"""
    rc, out = _sh_rc("tailscale version")
    if rc != 0 or not out:
        return ""
    return out.splitlines()[0].strip()

def _own_ip():
    """本机 Tailscale 内网 IP（100.64.0.0/10 段）：没登录 / 没起来返回 ""。
       tailscale ip -4 只认已登录的节点，退出登录后就报错，正好当登录判断。"""
    rc, out = _sh_rc("tailscale ip -4")
    if rc != 0:
        return ""
    return out.splitlines()[0].strip() if out else ""

def _logged_in():
    return bool(_own_ip())

def _status_json():
    """tailscale status --json：Self（本机）+ Peer（对端字典）。拿不到返回 None，
       调用方走纯文本 tailscale status 兜底。"""
    rc, out = _sh_rc("tailscale status --json")
    if rc != 0 or not out:
        return None
    try:
        st = json.loads(out)
        return st if isinstance(st, dict) else None
    except ValueError:
        return None

def _peers(st=None):
    """对端列表：[{ip, hostname, os, online}]；拿不到返回 None。"""
    if st is None:
        st = _status_json()
    if st is None:
        return None
    peers = []
    for p in (st.get("Peer") or {}).values():
        if not isinstance(p, dict):
            continue
        ips = p.get("TailscaleIPs") or []
        peers.append({"ip": ips[0] if ips else "",
                      "hostname": p.get("HostName", ""),
                      "os": p.get("OS", ""),
                      "online": bool(p.get("Online"))})
    return peers

def _valid_authkey(k):
    """登录用的 auth key：tskey-auth- 开头、够长、不带空白。API key
       （tskey-api-…）是调接口的，登录不了，单独拦。"""
    return bool(k) and k.startswith("tskey-auth-") and len(k) >= 20 and not re.search(r"\s", k)

# ── 配置存盘（0600，不含 key）────────────────────────────────────────────────
def _conf_load():
    """读回上次记的：{"tailscale_ip": .., "hostname": .., "exit_node": "on"/"off"}。
       只记本机 IP、主机名和出口节点开关——登录的 key 不在这里，tailscaled 自己
       的状态在 /var/lib/tailscale。"""
    cfg = {}
    try:
        for line in open(TS_CONF, encoding="utf-8"):
            k, _, v = line.strip().partition("=")
            if k and v:
                cfg[k.strip()] = v.strip()
    except OSError:
        pass
    return cfg

def _write_0600(path, text):
    """带凭据的文件一律 0600（CLAUDE.md 第一节）：os.open 建出来就是 0600，
       再 chmod 一道防着文件已经存在、权限是旧的。"""
    os.makedirs(BGP_DIR, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, text.encode())
    finally:
        os.close(fd)
    os.chmod(path, 0o600)

def _conf_save(cfg):
    _write_0600(TS_CONF, "".join(f"{k}={v}\n" for k, v in cfg.items()))

# ── auth key 存盘（0600，只存 key 本身）────────────────────────────────────────
def _save_key(key):
    """把 auth key 存进 TS_KEY_FILE：主脚本生成三份配置时自动调用，不用每次重填。
       调用方先校验过（可见输入、只印长度、API key 拦下来），这里只管写盘。"""
    _write_0600(TS_KEY_FILE, key.strip() + "\n")

def _key_saved_len():
    """已存的 key 有几位（只回长度，key 本身绝不回出来）：没存过回 0。"""
    try:
        return len(open(TS_KEY_FILE, encoding="utf-8").read().strip())
    except OSError:
        return 0

def _remove_key_file():
    """删掉存的 key 文件：有删到回 True（调用方好说明一句），没有回 False。"""
    try:
        os.remove(TS_KEY_FILE)
        return True
    except OSError:
        return False

# ── 写入三大配置的开关（0600，写 on/off；没有=开）──────────────────────────
def _ts_sub_on():
    """开关开着吗：文件里写着 off 才是关；没有文件、空文件、写坏了都当开着
       （默认开；1.0.5 存了 key 的老机器升级上来也不丢节点）。"""
    try:
        return open(TS_SUB_FLAG, encoding="utf-8").read().strip().lower() != "off"
    except OSError:
        return True

def _ts_sub_set(on):
    """开关状态存盘（0600，只写 on/off 两个字）。"""
    _write_0600(TS_SUB_FLAG, "on\n" if on else "off\n")

def _remove_sub_flag():
    """删掉开关状态文件：有删到回 True，没有回 False（退出登录 / 卸载时清掉）。"""
    try:
        os.remove(TS_SUB_FLAG)
        return True
    except OSError:
        return False

# ── 出口节点（sing-box 的 exit_node 用，9 号写）────────────────────────────
def _valid_exit_node(v):
    """出口节点填的要么是 100.64.0.0/10 段内的 IPv4，要么是非空主机名/域名
       （不带空白，不以点开头或结尾）。填错了生成配置时 sing-box 也连不上，
       所以这里先拦一道。"""
    if not v or re.search(r"\s", v):
        return False
    parts = v.split(".")
    if len(parts) == 4 and all(p.isdigit() for p in parts):
        try:
            a, b, c, d = (int(p) for p in parts)
        except ValueError:
            return False
        return a == 100 and 64 <= b <= 127 and 0 <= c <= 255 and 0 <= d <= 255
    return not v.startswith(".") and not v.endswith(".") and ".." not in v

def _save_exit_node(v):
    """把出口节点存进 TS_EXIT_NODE_FILE（0600，IP 或 MagicDNS 名，原样存，
       只去首尾空格）。调用方先校验过，这里只管写盘。"""
    _write_0600(TS_EXIT_NODE_FILE, v.strip() + "\n")

def _exit_node_saved():
    """已存的出口节点（去首尾空格）：没存过、空的回 ""。"""
    try:
        return open(TS_EXIT_NODE_FILE, encoding="utf-8").read().strip()
    except OSError:
        return ""

def _remove_exit_node_file():
    """删掉存的出口节点文件：有删到回 True，没有回 False（退出登录 / 卸载时清掉）。"""
    try:
        os.remove(TS_EXIT_NODE_FILE)
        return True
    except OSError:
        return False

def set_exit_node():
    """9 号：给 sing-box 的 exit_node 填出口节点（IP 或 MagicDNS 名）。
       聚合机没加进网络、没有本机 IP，靠这个值告诉它出口节点是谁；设完下次
       生成配置（03:20 或菜单 2 刷新）时 sing-box 的 exit_node 就用它。
       不用先加进网络也能设——存的是给配置用的，跟 7 号存 key 一个道理。
       mihomo 不用填：它用 auto:any 自动选。"""
    cur = _exit_node_saved()
    ui_title("设置出口节点（sing-box 用）")
    if cur:
        ui_kv("当前出口节点", cur)
    else:
        ui_kv("当前出口节点", "未设置")
    print("  只给 sing-box 的 exit_node 用：mihomo 用 auto:any 自动选，不用填。")
    print("  填 tailnet 里那台出口节点的 IP（100.64.0.0/10 段内）或 MagicDNS 名。")
    ui_items([(1, "设置出口节点", None),
              (2, "清除出口节点", None),
              (0, "返回", None)])
    c = _ask("选择: ").strip()
    if c == "1":
        v = _ask("  出口节点（IP 或主机名，空着取消）: ").strip()
        if not v:
            print("  已取消，什么都没动。")
            return
        if not _valid_exit_node(v):
            print("  " + _hl("1;31", "填的不对：要么是 100.64.0.0/10 段内的 IP，要么是主机名/域名（不带空格），重新填。"))
            return
        _save_exit_node(v)
        print(f"  ✔ 出口节点已存入（{v}），下次生成配置时 sing-box 的 exit_node 就用它")
        ui_tip("设完去菜单 2 刷新三大配置，或等 03:20 自动生成，客户端刷新订阅就生效")
    elif c == "2":
        if _remove_exit_node_file():
            print("  ✔ 出口节点已清除，生成配置时 sing-box 不再填 exit_node")
        else:
            print("  本来就没设，什么都没动。")
    elif c in ("0", ""):
        return
    else:
        print("  没这个编号，什么都没动。")

# ── 安装 ──────────────────────────────────────────────────────────────────────
def _dl_install_script(dest):
    """官方安装脚本落盘：curl 先试（-f 让 404 直接失败，不把报错页当脚本存下来），
       不行再走 urllib。两个都败就报错。跟 easytier 的 _dl_zip 一个做法：
       curl 必须带 check=True，不然失败也当没事 return，兜底跑不到。"""
    try:
        sh(f"curl -fsSL --connect-timeout 10 --max-time 120 -o {shlex.quote(dest)} {shlex.quote(TS_INSTALL_URL)}", check=True)
        if os.path.exists(dest) and os.path.getsize(dest) > 0:
            return
    except Exception:
        pass
    b = _fetch(TS_INSTALL_URL, timeout=120)
    if b is None:
        raise RuntimeError(f"从 Tailscale 下载安装脚本失败：{TS_INSTALL_URL}\n    （机器出不去网？换个能通的线路再来）")
    with open(dest, "wb") as f:
        f.write(b)

def install():
    """装 Tailscale 客户端（官方安装脚本，按系统走包管理器）。已装就跳过。"""
    if _installed():
        print(f"  ✔ Tailscale 已装（{_version()}）")
        return
    print("  下载 Tailscale 官方安装脚本…")
    _dl_install_script("/tmp/tailscale-install.sh")
    try:
        sh("sh /tmp/tailscale-install.sh", check=True)
    except RuntimeError as e:
        raise RuntimeError("安装脚本跑失败了（装一半就停了）：\n" + str(e)[:500])
    ver = _version()
    if not _installed() or not ver:
        raise RuntimeError("Tailscale 装完没找到 tailscale 命令：安装脚本可能中途失败了，重跑一次。")
    print(f"  ✔ Tailscale 装好了（{ver}）")

# ── 加入网络 ──────────────────────────────────────────────────────────────────
def _read_key():
    """粘 key：可见输入（仓库主人要求：不回显看不见、不知道粘没粘上）。
       _ask 优先读 /dev/tty，终端回显开着，粘完能看到；没 tty 就退回 input()。"""
    return _ask("  粘贴 auth key: ").strip()

def join():
    """进 tailnet：控制台 → 设置 → 钥匙 → 生成 auth key，粘过来。
       传给 tailscale 用 --auth-key=file: 指一张 0600 的临时文件，跑完立刻删；
       不记日志、不进进程命令行（ps 看不到）。加入成功后 key 自动存进
       /etc/bgpeer/tailscale.key（0600，只存 key 本身），生成配置时自动调用。"""
    if not _installed():
        print("  先跑 1 安装 Tailscale。")
        return
    ip = _own_ip()
    if ip:
        print(f"  ✔ 已在网络里（本机 Tailscale IP {ip}），要换网络先跑 4 退出登录。")
        return
    ui_title("加入网络")
    print("  去 Tailscale 控制台 → 设置 → 钥匙 → 生成 auth key，粘过来。")
    print("  key 只显示一次，形如 tskey-auth-…；别拿 API key（tskey-api-… 开头）来登录。")
    key = _read_key()
    print(f"  已输入 {len(key)} 位")   # 只印长度：让粘的人确认粘上了，key 本身绝不印出来
    if not key:
        print("  已取消，什么都没动。")
        return
    if key.startswith("tskey-api-"):
        print("  " + _hl("1;31", "这是 API key（调接口用的），登录不了：去钥匙那页重新生成 auth key。"))
        return
    if not _valid_authkey(key):
        print("  key 不对：得是 tskey-auth- 开头的，再去控制台复制一次。")
        return
    _write_0600(TS_KEY_TMP, key + "\n")
    try:
        sh("systemctl start tailscaled", check=False)   # 包管理器一般已经起了，起不来也不拦
        try:
            sh(f"tailscale up --auth-key=file:{shlex.quote(TS_KEY_TMP)}", check=True)
        except RuntimeError as e:
            raise RuntimeError("加入网络失败了：\n" + str(e)[:500]
                               + "\n    key 错了、过期了，或者 tailscaled 没起来（journalctl -u tailscaled 看一眼）")
    finally:
        try:
            os.remove(TS_KEY_TMP)
        except OSError:
            pass
    ip = ""
    for _ in range(10):          # 刚加进来要一两秒才拿到 IP，等一下
        ip = _own_ip()
        if ip:
            break
        time.sleep(1)
    if not ip:
        raise RuntimeError("加入看着是成了，但拿不到本机 Tailscale IP：跑 3 状态看一眼。")
    st = _status_json() or {}
    hostname = (st.get("Self") or {}).get("HostName") or socket.gethostname()
    cfg = {"tailscale_ip": ip, "hostname": hostname}
    print(f"  ✔ 已加入网络（本机 Tailscale IP {ip}）")
    ok, err = _advertise_exit_node(cfg)   # 默认开出口节点：开不起来只报一声，不影响已加入
    if ok:
        print("  ✔ 出口节点已默认开启（advertise 出去了）")
        _exit_approval_lines()
    else:
        print("  " + _hl("1;31", "出口节点没默认开起来（加入网络本身是好的）：") + err[:200])
        ui_tip("跑 6 出口节点再开一次")
    _conf_save(cfg)
    _save_key(key)   # 加入成功了才存：这次填的 key 留下来，生成配置时自动调用
    print("  ✔ auth key 已存入（仅 root 可读），生成配置时自动调用")
    ui_tip("请确认这把 key 是可重复用的（生成时勾了 Reusable）：一次性的加入时就花掉了，存了也没用")
    ui_tip("控制台 → 设备管理 里能看到这台机器；手机也装 Tailscale、登同一个账号就进同一个网")

# ── 保存 Auth Key（给已加入的老机器补存）──────────────────────────────────────
def save_key():
    """补存 auth key：已经加进网络的机器，不用重新加入也能把 key 存下来，
       生成配置时自动调用。跟 join 里一样的校验：可见输入、只印长度、API key 拦下来。
       key 不用先加进网络也能存——存的是给配置用的，不是要登录这台机器。"""
    n = _key_saved_len()
    if n:
        print(f"  已保存（{n} 位）：生成配置时自动调用。换一把就重新粘一次。")
    ui_title("保存 Auth Key（写入配置用）")
    print("  去 Tailscale 控制台 → 设置 → 钥匙 → 生成 auth key，粘过来。")
    print("  只存可重复用的 key（生成时勾了 Reusable）：一次性的加入时就花掉了，存了也没用。")
    key = _read_key()
    print(f"  已输入 {len(key)} 位")   # 只印长度：让粘的人确认粘上了，key 本身绝不印出来
    if not key:
        print("  已取消，什么都没动。")
        return
    if key.startswith("tskey-api-"):
        print("  " + _hl("1;31", "这是 API key（调接口用的），登录不了：去钥匙那页重新生成 auth key。"))
        return
    if not _valid_authkey(key):
        print("  key 不对：得是 tskey-auth- 开头的，再去控制台复制一次。")
        return
    _save_key(key)
    print("  ✔ auth key 已存入（仅 root 可读），生成配置时自动调用")

# ── 写入三大配置（开关）────────────────────────────────────────────────────
def ts_sub_toggle():
    """8 号开关：Tailscale 节点写进三大配置 / 从三大配置里拿掉。key 本身留着，
       下次想加回来再开就行，不用重新粘。切完马上调主脚本 ts-refresh 重生成
       三份配置（不动节点、不换 token、失败回滚原配置），不是只改标志等 03:20；
       主脚本找不着、重生成失败，开关就拨回去，免得标志和配置对不上。
       关掉是拿掉东西的操作：红字说清后果、默认否，跟 6 号关出口节点一个规矩。"""
    if not _key_saved_len():
        print("  先去 7 号存 key，再来开这个开关。")
        return
    on = _ts_sub_on()
    if on:
        ui_warn("关掉后三大配置里不再带 Tailscale 节点，客户端刷新订阅后 tailnet 的路就没了；key 还留着，想加回来再开就行")
        if _ask("  确认关掉写入三大配置？[y/N]: ").strip().lower() not in ("y", "yes"):
            print("  已取消，什么都没动。")
            return
    _ts_sub_set(not on)
    xy = BGP_DIR + "/xy-installer.py"
    if not os.path.exists(xy):
        _ts_sub_set(on)
        print("  没找到主脚本(xy-installer.py)，请从主面板进入本菜单。")
        return
    r = subprocess.run(f"python3 {xy} ts-refresh", shell=True)
    if r.returncode != 0:
        _ts_sub_set(on)
        print(f"  主脚本出错退出（退出码 {r.returncode}），开关已拨回去，没改动；直接跑看原因：python3 {xy} ts-refresh")
        return
    print(f"  ✔ 写入三大配置已{'关掉' if on else '打开'}，三份配置已刷新，客户端刷新一次订阅就是新的")

# ── 出口节点 ────────────────────────────────────────────────────────────────
def _enable_forwarding():
    """出口节点要转发流量：开 IPv4/IPv6 转发，写进 sysctl.d 持久化，当场生效。
       tailscale up --advertise-exit-node 转发没开会直接报错，先把这步做了。"""
    try:
        with open(TS_SYSCTL, "w", encoding="utf-8") as f:
            f.write("net.ipv4.ip_forward = 1\nnet.ipv6.conf.all.forwarding = 1\n")
    except OSError:
        pass
    sh(f"sysctl -p {shlex.quote(TS_SYSCTL)}", check=False)
    sh("sysctl -w net.ipv4.ip_forward=1 net.ipv6.conf.all.forwarding=1", check=False)

def _exit_conf_refresh(cfg):
    """开关翻完：把本机 IP / 主机名也刷进配置，免得以前只用 tailscale up 加进来、
       配置文件里还没有这两行。"""
    ip = _own_ip()
    if ip:
        cfg["tailscale_ip"] = ip
        st = _status_json() or {}
        cfg["hostname"] = (st.get("Self") or {}).get("HostName") or socket.gethostname()
    return cfg

def _advertise_exit_node(cfg):
    """开出口节点：先开 IP 转发，再 tailscale up --advertise-exit-node。
       返回 (True, "")；开不起来返回 (False, 原因)，配置里记 off。
       6 号开关开失败要报错、加入网络时默认开失败只报一声，调用方自己定。"""
    _enable_forwarding()
    try:
        sh("tailscale up --advertise-exit-node", check=True)
    except RuntimeError as e:
        cfg["exit_node"] = "off"
        return False, str(e)
    cfg["exit_node"] = "on"
    return True, ""

def _exit_approval_lines():
    """开完出口节点都要印的两行：控制台批准 + 手机端选法。"""
    print("  还差一步：控制台 → 设备管理 → 这台机器 → Edit route settings → 勾选 Use as exit node → 保存，批了才能用")
    ui_tip("手机端：Tailscale App → Exit Node → 选这台机器，手机流量就走这台 VPS 出去了")

def exit_node():
    """出口节点开关：这台 VPS 当出口，别的设备流量走它出去。
       开：先开转发，再 tailscale up --advertise-exit-node；光 advertise 还不够，
       控制台里要批一下，手机再在 Tailscale App 里选这台机器。
       关：在用它当出口的设备会断网，问一句再关。"""
    if not _installed():
        print("  先跑 1 安装 Tailscale。")
        return
    if not _logged_in():
        print("  先跑 2 加入网络，再来开出口节点。")
        return
    cfg = _conf_load()
    on = cfg.get("exit_node") == "on"
    ui_title("出口节点")
    if on:
        ui_kv("当前状态", _hl("1;32", "开着（别的设备能选这台机器当出口）"))
        ui_warn("关掉出口节点：在用这台当出口的设备会断网")
        if _ask("  确认关掉出口节点？[y/N]: ").strip().lower() not in ("y", "yes"):
            print("  已取消，什么都没动。")
            return
        try:
            sh("tailscale up --advertise-exit-node=false", check=True)
        except RuntimeError as e:
            raise RuntimeError("关出口节点失败了：\n" + str(e)[:500])
        cfg["exit_node"] = "off"
        _conf_save(_exit_conf_refresh(cfg))
        print("  ✔ 出口节点已关掉")
        return
    print("  当前状态：关着")
    ok, err = _advertise_exit_node(cfg)
    if not ok:
        raise RuntimeError("开出口节点失败了：\n" + err[:500]
                           + "\n    转发没开？sysctl net.ipv4.ip_forward 看一眼是不是 1")
    _conf_save(_exit_conf_refresh(cfg))
    print("  ✔ 出口节点已开（advertise 出去了）")
    _exit_approval_lines()

def status():
    """这一屏：本机状态 + 对端表。key 不在这里，印不出来，也不用印。"""
    ui_title("Tailscale 组网 · 状态")
    if not _installed():
        print("  " + _hl("2", "未安装，先跑 1 安装"))
        return
    ver = _version()
    if ver:
        ui_kv("客户端版本", ver)
    ip = _own_ip()
    if ip:
        st = _status_json()
        hostname = ((st or {}).get("Self") or {}).get("HostName") or socket.gethostname()
        ui_kv("当前状态", _hl("1;32", "已加入网络"))
        ui_kv("本机 Tailscale IP", ip)
        ui_kv("本机主机名", hostname)
        cfg = _conf_load()
        ui_kv("出口节点", _hl("1;32", "开着") if cfg.get("exit_node") == "on" else _hl("2", "关着"))
        ui_kv("写入三大配置", _hl("1;32", "开着") if _key_saved_len() and _ts_sub_on() else _hl("2", "关着"))
        peers = _peers(st)
        if peers is None:
            out = sh("tailscale status", check=False)
            if out:
                ui_line()
                print(out)
        elif peers:
            ui_line()
            for p in peers:
                mark = _hl("1;32", "在线") if p["online"] else _hl("2", "离线")
                print(f"  {p['ip'] or '-':<15} {p['hostname'] or '-' :<20} {p['os'] or '-' :<10} {mark}")
        else:
            print("  " + _hl("2", "对端是空的：别的机器还没加进来"))
    else:
        ui_kv("当前状态", _hl("1;31", "未加入网络"))
        print("  " + _hl("2", "跑 2 加入网络；也可以直接跑 tailscale up，按给的链接在浏览器里登录"))

def logout(assume_yes=False):
    """退出登录：这台机器离开 tailnet，内网 IP 收回。"""
    if not _installed() and not os.path.exists(TS_CONF):
        print("  Tailscale 没装，不用退。")
        return
    if _installed() and not _own_ip():
        print("  本机现在就没在网络里（没登录）。")
        try:
            os.remove(TS_CONF)
        except OSError:
            pass
        _remove_sub_flag()
        _remove_exit_node_file()
        if _remove_key_file():
            print("  存的 auth key 也一起删了，生成配置时不再带 Tailscale 节点。")
        return
    ui_warn("退出登录：这台机器离开 tailnet，内网 IP 收回，别的机器就连不上它了")
    if not assume_yes and _ask("  确认退出登录？[y/N]: ").strip().lower() not in ("y", "yes"):
        print("  已取消，什么都没动。")
        return
    sh("tailscale logout", check=False)
    try:
        os.remove(TS_CONF)
    except OSError:
        pass
    _remove_sub_flag()
    _remove_exit_node_file()
    if _remove_key_file():
        print("  存的 auth key 也一起删了，生成配置时不再带 Tailscale 节点。")
    print("  ✔ 已退出登录")

def uninstall(assume_yes=False):
    """整套撤干净：退出登录 + 客户端 + 节点身份。"""
    if not _installed() and not os.path.exists(TS_CONF) and not os.path.exists("/var/lib/tailscale"):
        print("  Tailscale 没装，不用卸。")
        return
    ui_warn("Tailscale 撤掉：退出登录，客户端和节点身份一起删，内网就断了")
    if not assume_yes and _ask("  确认卸载 Tailscale？[y/N]: ").strip().lower() not in ("y", "yes"):
        print("  已取消，什么都没动。")
        return
    sh("tailscale logout", check=False)
    for cmd in ("apt-get remove -y tailscale", "yum remove -y tailscale",
                "dnf remove -y tailscale", "apk del tailscale"):
        if shutil.which(cmd.split()[0]):
            sh(cmd, check=False)
            break
    sh(f"rm -f {TS_CONF}", check=False)
    had_key = _remove_key_file()
    _remove_sub_flag()
    _remove_exit_node_file()
    sh("rm -rf /var/lib/tailscale", check=False)
    print("  ✔ Tailscale 已卸载" + ("（存的 auth key 也一起删了）" if had_key else ""))

def menu():
    while True:
        ui_title("Tailscale 组网（多台机器一个虚拟内网）")
        ip = _own_ip() if _installed() else ""
        if _installed():
            ver = _version()
            if ip:
                st = f"已安装 {ver} · " + _hl("1;32", f"已加入 {ip}")
            else:
                st = f"已安装 {ver} · " + _hl("1;31", "未加入网络")
        else:
            st = _hl("2", "未安装")
        ui_kv("当前状态", st)
        ui_tip("加入网络要用 auth key：控制台 → 设置 → 钥匙 → 生成，key 只显示一次")
        ui_line()
        exit_cur = ("开着" if _conf_load().get("exit_node") == "on" else "关着") if ip else "未加入"
        key_n = _key_saved_len()
        key_cur = f"已保存（{key_n} 位）" if key_n else "未保存"
        sub_cur = "开着" if key_n and _ts_sub_on() else "关着"
        exit_node_cur = _exit_node_saved() or "未设置"
        ui_items([(1, "安装 Tailscale", None),
                  (2, "加入网络（默认开启出口节点）", ("已加入 " + ip) if ip else "未加入"),
                  (3, "状态", None),
                  (4, "退出登录", None),
                  (5, "卸载 Tailscale", None),
                  (6, "出口节点", exit_cur),
                  (7, "保存 Auth Key（写入配置用）", key_cur),
                  (8, "写入三大配置", sub_cur),
                  (9, "设置出口节点（sing-box 用）", exit_node_cur),
                  (0, "返回", None)])
        c = _ask("选择: ").strip()
        if c == "1":   install()
        elif c == "2": join()
        elif c == "3": status()
        elif c == "4": logout()
        elif c == "5": uninstall()
        elif c == "6": exit_node()
        elif c == "7": save_key()
        elif c == "8": ts_sub_toggle()
        elif c == "9": set_exit_node()
        elif c in ("0", ""):
            return

def main():
    act = sys.argv[1] if len(sys.argv) > 1 else ""
    if act in ("remove", "uninstall"):               # 菜单 21 那边以后要接就调这个；
        # --yes = 已经输过 yes，不再问
        uninstall(assume_yes="--yes" in sys.argv[2:])
    else:
        menu()

if __name__ == "__main__":
    main()
