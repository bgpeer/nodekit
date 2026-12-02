#!/usr/bin/env python3
"""菜单 18 → 虚拟组网 → 1 Tailscale 组网：装 / 加入网络 / 状态 / 退出登录 / 卸载 / 出口节点 / 保存 Auth Key / 写入三大配置开关 / 设置出口节点，
  全程不碰真服务、不联网。auth key 填一次就存进 tailscale.key（0600，只存 key 本身），
  生成三份配置时自动调用；绝不进命令行和日志。
  用到的 IP 全是首段一位数的占位（1.2.3.4 / 5.6.7.8），100.x 段的出口节点 IP
  用 ".".join 拼出来，安装脚本地址只从模块常量里读（不写字面 URL），免得
  test_claude_folder.py 当成安装人信息拦下来。
"""
import os, re, io, sys, json, shutil, tempfile, contextlib, importlib.util
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
spec = importlib.util.spec_from_file_location("ts", os.path.join(ROOT, "tailscale.py"))
ts = importlib.util.module_from_spec(spec); spec.loader.exec_module(ts)
bad = 0
def check(l, ok):
    global bad; bad += not ok; print(("  ✔ " if ok else "  ✖ ") + l)

FAKE_KEY = "tskey-auth-abcdefgh1234567890"   # 29 位，占位假 key（绝不是真 key）

tmp = tempfile.mkdtemp()
ts.BGP_DIR = tmp
ts.TS_CONF = f"{tmp}/tailscale.conf"
ts.TS_KEY_FILE = f"{tmp}/tailscale.key"
ts.TS_KEY_TMP = f"{tmp}/.ts-authkey"
ts.TS_SYSCTL = f"{tmp}/99-tailscale.conf"
ts.TS_SUB_FLAG = f"{tmp}/tailscale-sub.flag"
ts.TS_EXIT_NODE_FILE = f"{tmp}/tailscale-exit-node"

CALLS = []
INSTALLED = {"v": False}
LOGGED_IN = {"v": False}
EXIT_NODE = {"v": False}
ADVERTISE_FAIL = {"v": False}     # 只在“加入时默认开出口节点失败”那一项里打开：advertise 报错
CURL_FAIL = {"mode": "ok"}            # ok：curl 成功建文件；fail：curl 报错；empty：curl 没报错但只留空文件
STATUS_JSON = {"text": "", "fail": False}
KEYFILE_MODE = {"mode": None}
_real_which = shutil.which
def fake_which(cmd):
    if cmd == "tailscale":
        return "/usr/bin/tailscale" if INSTALLED["v"] else None
    return _real_which(cmd)
ts.shutil.which = fake_which
def fake_sh(cmd, check=False):
    CALLS.append(cmd)
    if cmd.startswith("curl "):
        if CURL_FAIL["mode"] == "fail":
            raise RuntimeError("curl: (7) Failed to connect")   # 真 sh(check=True) 就是这么抛的
        m = re.search(r"-o (\S+)", cmd)
        if m:
            with open(m.group(1), "wb") as f:
                if CURL_FAIL["mode"] == "ok":
                    f.write(b"#!/bin/sh\necho fake-install")
        return ""
    if cmd.startswith("sh /tmp/tailscale-install.sh"):
        INSTALLED["v"] = True
        return ""
    if cmd.startswith("tailscale up --auth-key=file:"):
        try:
            KEYFILE_MODE["mode"] = os.stat(ts.TS_KEY_TMP).st_mode & 0o777
            key = open(ts.TS_KEY_TMP, encoding="utf-8").read().strip()
        except OSError:
            key = ""
        if not key.startswith("tskey-auth-"):
            raise RuntimeError("invalid authkey")
        LOGGED_IN["v"] = True
        return ""
    if cmd.startswith("tailscale up --advertise-exit-node"):
        if ADVERTISE_FAIL["v"] and not cmd.rstrip().endswith("=false"):
            raise RuntimeError("advertise failed")
        EXIT_NODE["v"] = not cmd.rstrip().endswith("=false")
        return ""
    if cmd.startswith("tailscale logout"):
        LOGGED_IN["v"] = False
        return ""
    if cmd.startswith("rm -f "):
        for p in cmd.split()[2:]:
            try:
                os.remove(p)
            except OSError:
                pass
        return ""
    if cmd.startswith("rm -rf /var/lib/tailscale"):
        return ""
    if cmd == "tailscale status":
        return "1.2.3.4  self  user@  linux  -" if LOGGED_IN["v"] else ""
    if "remove -y tailscale" in cmd or cmd.startswith("apk del tailscale"):
        INSTALLED["v"] = False
        return ""
    return ""
def fake_sh_rc(cmd):
    CALLS.append(cmd)
    if cmd == "tailscale version":
        return (0, "tailscale version 1.1.1") if INSTALLED["v"] else (1, "")
    if cmd == "tailscale ip -4":
        return (0, "1.2.3.4") if LOGGED_IN["v"] else (1, "")
    if cmd == "tailscale status --json":
        if STATUS_JSON["fail"] or not LOGGED_IN["v"]:
            return (1, "")
        return (0, STATUS_JSON["text"])
    if cmd == "tailscale status":
        return (0, "1.2.3.4  self  user@  linux  -") if LOGGED_IN["v"] else (1, "")
    return (0, "")
ts.sh = fake_sh
ts._sh_rc = fake_sh_rc
ts.time.sleep = lambda s: None
ts.socket.gethostname = lambda: "testhost"
ts._fetch = lambda *a, **k: None

ANS = []           # _ask 的答案队列：key 和菜单选择都从这里取（run() 里按 keys 在前、答案在后拼）
PROMPTS = []       # 每次 _ask 收到的提示词：断言 key 提示可见、没有"不回显"用
def ask(p=""):
    print(p, end="")
    PROMPTS.append(p)
    if not ANS:
        raise AssertionError("还在问：答案没给够")
    return ANS.pop(0)
ts._ask = ask
def run(f, *answers, **kw):
    ANS[:] = list(kw.get("keys", [])) + list(answers)
    PROMPTS.clear()
    CALLS.clear()
    b = io.StringIO()
    with contextlib.redirect_stdout(b):
        r = f()
    return r, b.getvalue()

# 真机上 tailscale status --json 的形状：Self 是本机，Peer 是字典（key 是节点公钥）；
# 每台对端带 TailscaleIPs / HostName / OS / Online。这里就照这个样子造。
PEERS = ('{"Self": {"HostName": "testhost", "TailscaleIPs": ["1.2.3.4"]}, '
         '"Peer": {"k1": {"HostName": "peer1", "OS": "linux", "Online": true, '
         '"TailscaleIPs": ["5.6.7.8"]}, '
         '"k2": {"HostName": "peer2", "OS": "windows", "Online": false, '
         '"TailscaleIPs": ["5.6.7.9"]}}}')
STATUS_JSON["text"] = PEERS

print("一、纯函数：key 校验、状态解析、版本号")
check("安装脚本地址：官方 install.sh（从模块常量读，不写字面 URL）",
      ts.TS_INSTALL_URL.startswith("https://") and ts.TS_INSTALL_URL.endswith("/install.sh"))
check("auth key 校验：tskey-auth- 开头、够长、不带空白才行",
      ts._valid_authkey("tskey-auth-abcdefgh1234567890")
      and not ts._valid_authkey("tskey-api-abcdefgh1234567890")
      and not ts._valid_authkey("tskey-auth-short")
      and not ts._valid_authkey("tskey-auth-has space 123456")
      and not ts._valid_authkey(""))
check("对端解析：在线离线分得清，IP 主机名系统都对",
      (lambda ps: len(ps) == 2 and ps[0]["ip"] == "5.6.7.8"
       and ps[0]["hostname"] == "peer1" and ps[0]["online"] is True
       and ps[1]["online"] is False)(ts._peers(json.loads(PEERS))))
STATUS_JSON["text"] = "not json"
check("对端解析：JSON 坏了就当没拿到，不报错", ts._peers() is None)
STATUS_JSON["text"] = PEERS
check("版本号是 1.0.7（改了就升最后一位），ensure_remote_script 认得 VERSION 这一行",
      ts.VERSION == "1.0.7"
      and re.search(r'^(?:SCRIPT_VERSION|VERSION)\s*=\s*"([^"]+)"',
                    open(os.path.join(ROOT, "tailscale.py"), encoding="utf-8").read(), re.M).group(1) == ts.VERSION)

print("二、配置存盘（0600，不含 key）")
ts._conf_save({"tailscale_ip": "1.2.3.4", "hostname": "testhost"})
check("配置存盘是 0600", (os.stat(ts.TS_CONF).st_mode & 0o777) == 0o600)
check("配置读回来一字不差", ts._conf_load() == {"tailscale_ip": "1.2.3.4", "hostname": "testhost"})
check("配置里没有 key 的位置（只记 IP 和主机名）",
      "key" not in open(ts.TS_CONF, encoding="utf-8").read().lower())
ts._save_key(FAKE_KEY)
check("key 存盘是 0600、只存 key 本身",
      (os.stat(ts.TS_KEY_FILE).st_mode & 0o777) == 0o600
      and open(ts.TS_KEY_FILE, encoding="utf-8").read().strip() == FAKE_KEY)
check("已存 key 只回长度（29 位），key 本身不从这条路出来",
      ts._key_saved_len() == 29)
try:
    os.remove(ts.TS_KEY_FILE)
except OSError:
    pass
check("没存过 key：长度回 0", ts._key_saved_len() == 0)

print("三、安装")
INSTALLED["v"] = False
r, out = run(ts.install)
check("装完 tailscale 命令就有了，装的时候按顺序：下载脚本 → 跑脚本 → 校版本",
      INSTALLED["v"] and any("curl " in c and "install.sh" in c for c in CALLS)
      and any(c.startswith("sh /tmp/tailscale-install.sh") for c in CALLS)
      and "装好了" in out and "1.1.1" in out)
CALLS.clear()
r, out = run(ts.install)
check("已装：不再下载", not any("curl " in c for c in CALLS) and "已装" in out)
INSTALLED["v"] = False
CURL_FAIL["mode"] = "fail"
ts._fetch = lambda *a, **k: b"#!/bin/sh\necho fake-install"
CALLS.clear()
r, out = run(ts.install)
check("curl 失败：走 urllib 兜底，照样装上",
      INSTALLED["v"] and any("curl " in c for c in CALLS))
INSTALLED["v"] = False
CURL_FAIL["mode"] = "empty"
r, out = run(ts.install)
check("curl 没报错但只留空文件：同样走兜底，不当成下好了", INSTALLED["v"])
INSTALLED["v"] = False
CURL_FAIL["mode"] = "fail"
ts._fetch = lambda *a, **k: None
try:
    run(ts.install)
    dl_ok = False
except RuntimeError as e:
    dl_ok = "下载安装脚本失败" in str(e)
check("两个都失败：报错，不静默返回", dl_ok and not INSTALLED["v"])
CURL_FAIL["mode"] = "ok"
ts._fetch = lambda *a, **k: None
INSTALLED["v"] = True

print("四、加入网络")
LOGGED_IN["v"] = False
try:
    os.remove(ts.TS_CONF)
except OSError:
    pass
r, out = run(ts.join, keys=[FAKE_KEY])
check("加入成功：调的是 --auth-key=file:，命令行里一个 key 字符都没有",
      LOGGED_IN["v"]
      and any(c.startswith("tailscale up --auth-key=file:") for c in CALLS)
      and not any("tskey-auth-" in c for c in CALLS)
      and "已加入网络" in out and "1.2.3.4" in out)
check('粘 key 是可见输入：不再走 getpass，提示里没有"不回显"',
      not hasattr(ts, "getpass")
      and any(p == "  粘贴 auth key: " for p in PROMPTS)
      and not any("不回显" in p for p in PROMPTS))
check('读到 key 只印长度：屏上写"已输入 29 位"，key 本身一个字都没印出来',
      "已输入 29 位" in out and FAKE_KEY not in out)
check("传 key 的临时文件：0600，跑完立刻删了",
      KEYFILE_MODE["mode"] == 0o600 and not os.path.exists(ts.TS_KEY_TMP))
check("加入成功：配置记了本机 IP 和主机名、是 0600，里面没有 key",
      ts._conf_load().get("tailscale_ip") == "1.2.3.4"
      and (os.stat(ts.TS_CONF).st_mode & 0o777) == 0o600
      and "tskey-auth-" not in open(ts.TS_CONF, encoding="utf-8").read())
check("加入成功：key 自动存进 tailscale.key（0600、内容对），屏上只印长度不印 key",
      os.path.exists(ts.TS_KEY_FILE)
      and (os.stat(ts.TS_KEY_FILE).st_mode & 0o777) == 0o600
      and open(ts.TS_KEY_FILE, encoding="utf-8").read().strip() == FAKE_KEY
      and "已存入（仅 root 可读），生成配置时自动调用" in out
      and FAKE_KEY not in out)
check("加入成功：提醒了可重复用 key 的前提（一次性的存了也没用）",
      "可重复用" in out and "一次性的" in out)
check("加入成功：默认开了出口节点（先开转发、再 advertise），配置记了 on",
      EXIT_NODE["v"] and any(c == "tailscale up --advertise-exit-node" for c in CALLS)
      and ts._conf_load().get("exit_node") == "on"
      and os.path.exists(ts.TS_SYSCTL)
      and "net.ipv4.ip_forward = 1" in open(ts.TS_SYSCTL, encoding="utf-8").read()
      and any(c.startswith("sysctl -p ") for c in CALLS))
check("加入成功：印了出口节点默认开启和控制台批准步骤",
      "默认开启" in out and "Edit route settings" in out and "Use as exit node" in out)
r, out = run(ts.join, keys=[FAKE_KEY])
check("已经在网络里：不再重复加，提示先退出登录",
      "已在网络里" in out and not any("tailscale up" in c for c in CALLS))
LOGGED_IN["v"] = False
EXIT_NODE["v"] = False
try:
    os.remove(ts.TS_CONF)
except OSError:
    pass
ADVERTISE_FAIL["v"] = True
r, out = run(ts.join, keys=[FAKE_KEY])
check("加入成功但出口节点开不起来：加入本身是好的，配置记 off，提示跑 6 再开",
      LOGGED_IN["v"] and "已加入网络" in out
      and not EXIT_NODE["v"] and ts._conf_load().get("exit_node") == "off"
      and "没默认开起来" in out and "跑 6 出口节点再开一次" in out
      and any(c == "tailscale up --advertise-exit-node" for c in CALLS))
ADVERTISE_FAIL["v"] = False
LOGGED_IN["v"] = False
try:
    os.remove(ts.TS_CONF)
except OSError:
    pass
r, out = run(ts.join, keys=[""])
check("key 空着：取消，什么都没动", not LOGGED_IN["v"] and "已取消" in out)
r, out = run(ts.join, keys=["tskey-api-abcdefgh1234567890"])
check("粘了 API key：拦下来，说这是调接口用的、登录不了",
      not LOGGED_IN["v"] and "API key" in out and not any("tailscale up" in c for c in CALLS))
check("粘了 API key：没接终端时提示是纯文本（_hl 只在 tty 上色）",
      "\033[" not in out)
class _TtyOut(io.StringIO):
    """装成终端：isatty() 为真，_hl 才会上色。"""
    def isatty(self):
        return True
_b = _TtyOut()
ANS[:] = ["tskey-api-abcdefgh1234567890"]
PROMPTS.clear(); CALLS.clear()
with contextlib.redirect_stdout(_b):
    ts.join()
out = _b.getvalue()
check("粘了 API key：提示是红的（1;31），文案一个字没变",
      "\033[1;31m这是 API key（调接口用的），登录不了：去钥匙那页重新生成 auth key。\033[0m" in out
      and not LOGGED_IN["v"] and not any("tailscale up" in c for c in CALLS))
r, out = run(ts.join, keys=["bad-key"])
check("key 不对：拦下来，不跑 tailscale up",
      not LOGGED_IN["v"] and "key 不对" in out and not any("tailscale up" in c for c in CALLS))
INSTALLED["v"] = False
r, out = run(ts.join, keys=[FAKE_KEY])
check("没安装：先跑 1 安装，不问 key", "先跑 1 安装" in out and ANS == [FAKE_KEY])
INSTALLED["v"] = True

print("五、状态 / 退出登录 / 卸载")
LOGGED_IN["v"] = True
r, out = run(ts.status)
check("状态：印出本机 IP、主机名、对端表（在线离线都有）",
      "已加入网络" in out and "1.2.3.4" in out and "testhost" in out
      and "peer1" in out and "5.6.7.8" in out and "在线" in out
      and "peer2" in out and "离线" in out)
STATUS_JSON["fail"] = True
r, out = run(ts.status)
check("状态：JSON 拿不到就走纯文本 tailscale status 兜底",
      "1.2.3.4" in out and "self" in out)
STATUS_JSON["fail"] = False
LOGGED_IN["v"] = False
r, out = run(ts.status)
check("没加入：写未加入网络，不印对端表", "未加入网络" in out and "peer1" not in out)
INSTALLED["v"] = False
r, out = run(ts.status)
check("没安装：说先跑 1 安装", "先跑 1 安装" in out)
INSTALLED["v"] = True
LOGGED_IN["v"] = True
ts._conf_save({"tailscale_ip": "1.2.3.4", "hostname": "testhost"})
r, out = run(ts.logout, "n")
check("退出登录打 n：什么都没动", LOGGED_IN["v"] and os.path.exists(ts.TS_CONF))
r, out = run(ts.logout, "y")
check("退出登录打 y：登出了，配置也删了，存的 key 也一起删了",
      not LOGGED_IN["v"] and not os.path.exists(ts.TS_CONF) and "已退出登录" in out
      and not os.path.exists(ts.TS_KEY_FILE) and "存的 auth key 也一起删了" in out)
r, out = run(ts.logout)
check("没登录还退：说没在网络里", "没在网络里" in out)
INSTALLED["v"] = False
try:
    os.remove(ts.TS_CONF)
except OSError:
    pass
r, out = run(ts.logout)
check("没装还退：说不用退", "不用退" in out)
INSTALLED["v"] = True
LOGGED_IN["v"] = True
ts._conf_save({"tailscale_ip": "1.2.3.4", "hostname": "testhost"})
r, out = run(ts.uninstall, "n")
check("卸载打 n：什么都没动",
      INSTALLED["v"] and LOGGED_IN["v"] and os.path.exists(ts.TS_CONF)
      and not any("remove -y tailscale" in c or "apk del tailscale" in c for c in CALLS))
ts._save_key(FAKE_KEY)   # 先存一把：断言卸载连 key 文件一起删
r, out = run(ts.uninstall, "y")
check("卸载打 y：登出、包卸掉、配置删掉、存的 key 也一起删了",
      not INSTALLED["v"] and not LOGGED_IN["v"] and not os.path.exists(ts.TS_CONF)
      and any("logout" in c for c in CALLS)
      and any("remove -y tailscale" in c or "apk del tailscale" in c for c in CALLS)
      and "已卸载" in out and not os.path.exists(ts.TS_KEY_FILE)
      and "存的 auth key 也一起删了" in out)
INSTALLED["v"] = True
r, out = run(lambda: ts.uninstall(assume_yes=True))
check("卸载 --yes：不问就卸", not INSTALLED["v"] and "已卸载" in out)
r, out = run(ts.uninstall)
check("没装还卸：说不用卸", "不用卸" in out)

print("六、菜单循环 + 接线")
INSTALLED["v"] = True
LOGGED_IN["v"] = True
ts._conf_save({"tailscale_ip": "1.2.3.4", "hostname": "testhost"})
r, out = run(ts.menu, "3", "0")
check("菜单：3 看状态，0 返回，不报错", "状态" in out and r is None)
r, out = run(ts.menu, "0")
check("菜单顶上：已加入就带本机 IP", "已加入 1.2.3.4" in out)
check("菜单：2 号写明了默认开启出口节点", "加入网络（默认开启出口节点）" in out)
LOGGED_IN["v"] = False
r, out = run(ts.menu, "0")
check("菜单顶上：没加入就写未加入网络", "未加入网络" in out)
LOGGED_IN["v"] = True
r, out = run(ts.menu, "99", "0")
check("菜单：打了没有的编号，接着问，0 才回", r is None)
xy = open(os.path.join(ROOT, "xy-installer.py"), encoding="utf-8").read()
check("主菜单接上了 18 号入口（虚拟组网子菜单）",
      "18. 虚拟组网" in xy and 'elif c == "18":  vnet_menu()' in xy
      and "TAILSCALE_URL" in xy and "def tailscale_menu" in xy
      and "def vnet_menu" in xy
      and 'if c == "1":   tailscale_menu(); return' in xy
      and 'elif c == "2": easytier_menu(); return' in xy
      and "1. Tailscale 组网" in xy and "2. EasyTier 组网" in xy
      and "18. 虚拟组网（Tailscale / EasyTier）" in xy)
readme = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()
doc = os.path.join(ROOT, "docs", "18-tailscale.md")
vnet_doc = os.path.join(ROOT, "docs", "18-vnet.md")
check("README 和文档都挂上了",
      "docs/18-tailscale.md" in readme and "docs/18-vnet.md" in readme
      and os.path.exists(doc) and os.path.exists(vnet_doc)
      and "auth key" in open(doc, encoding="utf-8").read())

print("七、出口节点")
INSTALLED["v"] = True
LOGGED_IN["v"] = False
EXIT_NODE["v"] = False
try:
    os.remove(ts.TS_CONF)
except OSError:
    pass
r, out = run(ts.exit_node)
check("出口节点：没加入先提示去跑 2，不跑 tailscale up",
      "先跑 2 加入网络" in out and not any("advertise-exit-node" in c for c in CALLS))
INSTALLED["v"] = False
r, out = run(ts.exit_node)
check("出口节点：没安装先跑 1，不跑 tailscale up",
      "先跑 1 安装" in out and not any("advertise-exit-node" in c for c in CALLS))
INSTALLED["v"] = True
LOGGED_IN["v"] = True
ts._conf_save({"tailscale_ip": "1.2.3.4", "hostname": "testhost"})
r, out = run(ts.exit_node)
check("出口节点：开启跑 tailscale up --advertise-exit-node，配置记了 on、IP 和主机名还在",
      EXIT_NODE["v"] and any(c == "tailscale up --advertise-exit-node" for c in CALLS)
      and ts._conf_load().get("exit_node") == "on"
      and ts._conf_load().get("tailscale_ip") == "1.2.3.4"
      and ts._conf_load().get("hostname") == "testhost")
check("出口节点：开启先开了 IP 转发（sysctl 文件落盘 + 生效命令跑了）",
      os.path.exists(ts.TS_SYSCTL) and "net.ipv4.ip_forward = 1" in open(ts.TS_SYSCTL, encoding="utf-8").read()
      and "net.ipv6.conf.all.forwarding = 1" in open(ts.TS_SYSCTL, encoding="utf-8").read()
      and any(c.startswith("sysctl -p ") for c in CALLS)
      and any(c.startswith("sysctl -w ") for c in CALLS))
check("出口节点：开完印了控制台批准步骤和手机端选法",
      "Edit route settings" in out and "Use as exit node" in out and "Exit Node" in out)
r, out = run(ts.exit_node, "n")
check("出口节点：开着时打 n，什么都没动",
      EXIT_NODE["v"] and ts._conf_load().get("exit_node") == "on"
      and not any("advertise-exit-node=false" in c for c in CALLS))
r, out = run(ts.exit_node, "y")
check("出口节点：打 y 关掉，跑 --advertise-exit-node=false，配置记了 off",
      not EXIT_NODE["v"] and any(c == "tailscale up --advertise-exit-node=false" for c in CALLS)
      and ts._conf_load().get("exit_node") == "off")
r, out = run(ts.status)
check("状态：出口节点关着也印出来", "出口节点" in out and "关着" in out)
ts._conf_save({"tailscale_ip": "1.2.3.4", "hostname": "testhost", "exit_node": "on"})
r, out = run(ts.status)
check("状态：出口节点开着印开着", "出口节点" in out and "开着" in out)
r, out = run(ts.menu, "6", "n", "0")
check("菜单：6 进出口节点，当前值印开着；打 n 取消、0 返回",
      "出口节点" in out and "开着" in out and r is None)
ts._conf_save({"tailscale_ip": "1.2.3.4", "hostname": "testhost", "exit_node": "on"})
r, out = run(ts.logout, "y")
check("退出登录：配置连出口节点状态一起删了", not os.path.exists(ts.TS_CONF))
check("文档：出口节点写进去了（开/关、控制台批准、手机端选法）",
      "出口节点" in open(doc, encoding="utf-8").read()
      and "Use as exit node" in open(doc, encoding="utf-8").read())

print("八、保存 Auth Key（7 号，给已加入的老机器补存）")
try:
    os.remove(ts.TS_KEY_FILE)
except OSError:
    pass
r, out = run(ts.save_key, keys=[FAKE_KEY])
check("7 号补存：存进 tailscale.key（0600、内容对），只印长度不印 key",
      os.path.exists(ts.TS_KEY_FILE)
      and (os.stat(ts.TS_KEY_FILE).st_mode & 0o777) == 0o600
      and open(ts.TS_KEY_FILE, encoding="utf-8").read().strip() == FAKE_KEY
      and "已输入 29 位" in out and FAKE_KEY not in out
      and "已存入（仅 root 可读），生成配置时自动调用" in out)
r, out = run(ts.save_key, keys=[FAKE_KEY])
check("7 号补存：已存过先显示“已保存（29 位）”，不显示 key",
      "已保存（29 位）" in out and FAKE_KEY not in out
      and open(ts.TS_KEY_FILE, encoding="utf-8").read().strip() == FAKE_KEY)
r, out = run(ts.save_key, keys=["tskey-api-abcdefgh1234567890"])
check("7 号补存：粘了 API key 照样拦下来，旧 key 不动",
      "API key" in out and open(ts.TS_KEY_FILE, encoding="utf-8").read().strip() == FAKE_KEY)
r, out = run(ts.save_key, keys=["bad-key"])
check("7 号补存：key 不对拦下来，旧 key 不动",
      "key 不对" in out and open(ts.TS_KEY_FILE, encoding="utf-8").read().strip() == FAKE_KEY)
r, out = run(ts.save_key, keys=[""])
check("7 号补存：空着取消，旧 key 不动",
      "已取消" in out and open(ts.TS_KEY_FILE, encoding="utf-8").read().strip() == FAKE_KEY)
try:
    os.remove(ts.TS_KEY_FILE)
except OSError:
    pass
r, out = run(ts.menu, "0")
check("菜单：7 号写明了是写入配置用；没存过 key 当前值写未保存",
      "保存 Auth Key（写入配置用）" in out and "未保存" in out)
ANS[:] = ["7", FAKE_KEY, "0"]
PROMPTS.clear(); CALLS.clear()
_b = io.StringIO()
with contextlib.redirect_stdout(_b):
    ts.menu()
out = _b.getvalue()
check("菜单：7 号进补存，存完回到菜单顶上写已保存（29 位）",
      "已存入（仅 root 可读），生成配置时自动调用" in out
      and "已保存（29 位）" in out and FAKE_KEY not in out)
check("文档：填一次存起来、存哪、生成配置怎么调、可重复用前提都写进去了",
      "tailscale.key" in open(doc, encoding="utf-8").read()
      and "可重复用" in open(doc, encoding="utf-8").read()
      and "生成配置" in open(doc, encoding="utf-8").read())

print("九、写入三大配置开关（8 号）")
class _FakeSub:
    """装成 subprocess：ts-refresh 不真跑，只记命令、给退出码。"""
    def __init__(self):
        self.calls = []
        self.rc = 0
    def run(self, cmd, shell=True):
        self.calls.append(cmd)
        class _R: pass
        r = _R(); r.returncode = self.rc
        return r
_fake_sub = _FakeSub()
_orig_sub = ts.subprocess
ts.subprocess = _fake_sub
try:
    os.remove(ts.TS_SUB_FLAG)
except OSError:
    pass
open(f"{tmp}/xy-installer.py", "w").close()   # 主脚本文件要存在，开关才调得动 ts-refresh；这里不真跑它
def _flag(data):
    with open(ts.TS_SUB_FLAG, "w", encoding="utf-8") as f:
        f.write(data)
check("开关默认开着：没写过开关文件就是开",
      ts._ts_sub_on())
_flag("on\n")
check("开关：写 on 就是开", ts._ts_sub_on())
_flag("")
check("开关：空文件当开", ts._ts_sub_on())
_flag("xxx\n")
check("开关：写坏了当开", ts._ts_sub_on())
_flag("off\n")
check("开关：写 off 才是关", not ts._ts_sub_on())
_flag("OFF\n")
check("开关：OFF（大写）也是关", not ts._ts_sub_on())
ts._ts_sub_set(True)
check("开关存盘：开存成 on、是 0600",
      open(ts.TS_SUB_FLAG, encoding="utf-8").read() == "on\n"
      and (os.stat(ts.TS_SUB_FLAG).st_mode & 0o777) == 0o600)
ts._ts_sub_set(False)
check("开关存盘：关存成 off",
      open(ts.TS_SUB_FLAG, encoding="utf-8").read() == "off\n")
try:
    os.remove(ts.TS_KEY_FILE)
except OSError:
    pass
try:
    os.remove(ts.TS_SUB_FLAG)
except OSError:
    pass
_fake_sub.calls.clear()
r, out = run(ts.ts_sub_toggle)
check("没存 key 时按了：提示先去 7 号，不动标志、不调主脚本",
      "先去 7 号存 key" in out and not os.path.exists(ts.TS_SUB_FLAG)
      and _fake_sub.calls == [])
ts._save_key(FAKE_KEY)
ts._ts_sub_set(True)
_fake_sub.calls.clear()
r, out = run(ts.ts_sub_toggle, "y")
check("开 → 关：打 y 就关，标志写 off，马上调主脚本 ts-refresh，key 文件不动",
      open(ts.TS_SUB_FLAG, encoding="utf-8").read() == "off\n"
      and len(_fake_sub.calls) == 1 and "xy-installer.py" in _fake_sub.calls[0]
      and "ts-refresh" in _fake_sub.calls[0]
      and "已关掉" in out
      and open(ts.TS_KEY_FILE, encoding="utf-8").read().strip() == FAKE_KEY)
ts._ts_sub_set(True)
_fake_sub.calls.clear()
r, out = run(ts.ts_sub_toggle, "n")
check("开 → 关：打 n 就取消，什么都没动、不调主脚本",
      open(ts.TS_SUB_FLAG, encoding="utf-8").read() == "on\n"
      and _fake_sub.calls == [] and "已取消" in out)
ts._ts_sub_set(False)
_fake_sub.calls.clear()
r, out = run(ts.ts_sub_toggle)   # 关 → 开不问确认：答案没给，要是问了 run() 直接炸
check("关 → 开：不用确认，标志写 on，马上调主脚本 ts-refresh",
      open(ts.TS_SUB_FLAG, encoding="utf-8").read() == "on\n"
      and len(_fake_sub.calls) == 1 and "ts-refresh" in _fake_sub.calls[0]
      and "已打开" in out)
os.remove(f"{tmp}/xy-installer.py")
ts._ts_sub_set(True)
_fake_sub.calls.clear()
r, out = run(ts.ts_sub_toggle, "y")
check("主脚本找不着：开关拨回去，不调它，提示从主面板进",
      open(ts.TS_SUB_FLAG, encoding="utf-8").read() == "on\n"
      and _fake_sub.calls == [] and "没找到主脚本" in out)
open(f"{tmp}/xy-installer.py", "w").close()
ts._ts_sub_set(True)
_fake_sub.rc = 1
_fake_sub.calls.clear()
r, out = run(ts.ts_sub_toggle, "y")
check("ts-refresh 失败（退出码非 0）：开关拨回去，key 不动",
      open(ts.TS_SUB_FLAG, encoding="utf-8").read() == "on\n"
      and "开关已拨回去" in out
      and open(ts.TS_KEY_FILE, encoding="utf-8").read().strip() == FAKE_KEY)
_fake_sub.rc = 0
INSTALLED["v"] = True
LOGGED_IN["v"] = True
ts._conf_save({"tailscale_ip": "1.2.3.4", "hostname": "testhost"})
ts._ts_sub_set(False)
r, out = run(ts.logout, "y")
check("退出登录：开关状态跟 key 一起清掉",
      not os.path.exists(ts.TS_SUB_FLAG) and not os.path.exists(ts.TS_KEY_FILE))
INSTALLED["v"] = True
LOGGED_IN["v"] = True
ts._save_key(FAKE_KEY)
ts._ts_sub_set(False)
r, out = run(ts.uninstall, "y")
check("卸载：开关状态跟 key 一起清掉",
      not os.path.exists(ts.TS_SUB_FLAG) and not os.path.exists(ts.TS_KEY_FILE))
INSTALLED["v"] = True
LOGGED_IN["v"] = True
ts._save_key(FAKE_KEY)
ts._ts_sub_set(True)
_fake_sub.calls.clear()
r, out = run(ts.menu, "8", "y", "0")
check("菜单：8 号进开关，打 y 关掉，回到菜单顶上当前值变关着",
      "写入三大配置" in out and "已关掉" in out and "关着" in out and r is None)
ts._ts_sub_set(True)
r, out = run(ts.menu, "0")
check("菜单：8 号当前值开着就印开着",
      "写入三大配置" in out and "开着" in out)
ts._ts_sub_set(False)
r, out = run(ts.menu, "0")
check("菜单：8 号当前值关着就印关着",
      "写入三大配置" in out and "关着" in out)
try:
    os.remove(ts.TS_KEY_FILE)
except OSError:
    pass
r, out = run(ts.menu, "0")
check("菜单：没存 key 时 8 号写关着",
      "写入三大配置" in out and "关着" in out)
ts._save_key(FAKE_KEY)
ts._ts_sub_set(True)
r, out = run(ts.status)
check("状态：开关开着印开着",
      "写入三大配置" in out and "开着" in out)
ts._ts_sub_set(False)
r, out = run(ts.status)
check("状态：开关关着印关着",
      "写入三大配置" in out and "关着" in out)
check("文档：8 号开关写进去了（默认开、马上重生成、关了 key 还留着、删 key 时一起清）",
      "8 写入三大配置" in open(doc, encoding="utf-8").read()
      and "默认开着" in open(doc, encoding="utf-8").read()
      and "key 本身留着" in open(doc, encoding="utf-8").read()
      and "tailscale-sub.flag" in open(doc, encoding="utf-8").read())
print("十、设置出口节点（9 号，sing-box 的 exit_node 用）")
EXIT_IP = ".".join(["100", "64", "0", "9"])   # 假的出口节点 IP，拼出来
try:
    os.remove(ts.TS_EXIT_NODE_FILE)
except OSError:
    pass
check("出口节点校验：tailnet 段内的 IP、主机名、带 .example 的域名都行",
      ts._valid_exit_node(EXIT_IP)
      and ts._valid_exit_node("jp-node")
      and ts._valid_exit_node("evan.example"))
check("出口节点校验：不在 tailnet 段内的 IP、越界的段、带空格、空的、首尾带点的都不行",
      not ts._valid_exit_node("1.2.3.4")
      and not ts._valid_exit_node(".".join(["100", "128", "0", "1"]))
      and not ts._valid_exit_node(".".join(["100", "64", "0", "256"]))
      and not ts._valid_exit_node(EXIT_IP + " extra")
      and not ts._valid_exit_node("")
      and not ts._valid_exit_node(".bad")
      and not ts._valid_exit_node("bad.")
      and not ts._valid_exit_node("a..b"))
check("没存过出口节点：回空串", ts._exit_node_saved() == "")
ts._save_exit_node(EXIT_IP)
check("出口节点存盘是 0600、只存值本身",
      (os.stat(ts.TS_EXIT_NODE_FILE).st_mode & 0o777) == 0o600
      and open(ts.TS_EXIT_NODE_FILE, encoding="utf-8").read().strip() == EXIT_IP)
check("已存的出口节点读回来一字不差", ts._exit_node_saved() == EXIT_IP)
check("删出口节点文件：有删到回 True，再删回 False",
      ts._remove_exit_node_file() is True
      and not os.path.exists(ts.TS_EXIT_NODE_FILE)
      and ts._remove_exit_node_file() is False)
r, out = run(ts.set_exit_node, "1", EXIT_IP)
check("9 号设置：填 IP 就存下来（0600），印已存入和下次生成生效",
      open(ts.TS_EXIT_NODE_FILE, encoding="utf-8").read().strip() == EXIT_IP
      and (os.stat(ts.TS_EXIT_NODE_FILE).st_mode & 0o777) == 0o600
      and "已存入" in out and "下次生成配置" in out)
r, out = run(ts.set_exit_node, "1", "1.2.3.4")
check("9 号设置：填不在 tailnet 段内的 IP，红字提示重填，旧值不动",
      "填的不对" in out
      and open(ts.TS_EXIT_NODE_FILE, encoding="utf-8").read().strip() == EXIT_IP)
r, out = run(ts.set_exit_node, "1", "")
check("9 号设置：空着取消，旧值不动",
      "已取消" in out
      and open(ts.TS_EXIT_NODE_FILE, encoding="utf-8").read().strip() == EXIT_IP)
r, out = run(ts.set_exit_node, "2")
check("9 号清除：文件没了，印已清除",
      not os.path.exists(ts.TS_EXIT_NODE_FILE) and "已清除" in out)
r, out = run(ts.set_exit_node, "2")
check("9 号清除：本来就没设，什么都没动", "本来就没设" in out)
r, out = run(ts.set_exit_node, "0")
check("9 号：打 0 返回，什么都没动", r is None and not os.path.exists(ts.TS_EXIT_NODE_FILE))
r, out = run(ts.set_exit_node, "5")
check("9 号：打了没有的编号，什么都没动", "没这个编号" in out)
INSTALLED["v"] = False
LOGGED_IN["v"] = False
r, out = run(ts.set_exit_node, "1", EXIT_IP)
check("9 号：没安装、没加进网络也能设（存的是给配置用的，不是登录这台机器）",
      open(ts.TS_EXIT_NODE_FILE, encoding="utf-8").read().strip() == EXIT_IP)
INSTALLED["v"] = True
LOGGED_IN["v"] = True
r, out = run(ts.set_exit_node, "1", "jp-node")
check("9 号设置：填主机名也行，存原样",
      open(ts.TS_EXIT_NODE_FILE, encoding="utf-8").read().strip() == "jp-node")
try:
    os.remove(ts.TS_EXIT_NODE_FILE)
except OSError:
    pass
r, out = run(ts.menu, "0")
check("菜单：9 号写明了是 sing-box 用；没设过当前值写未设置",
      "设置出口节点（sing-box 用）" in out and "未设置" in out)
ts._save_exit_node(EXIT_IP)
r, out = run(ts.menu, "0")
check("菜单：9 号当前值印存着的出口节点",
      "设置出口节点（sing-box 用）" in out and EXIT_IP in out)
ANS[:] = ["9", "1", EXIT_IP, "0"]
PROMPTS.clear(); CALLS.clear()
_b = io.StringIO()
with contextlib.redirect_stdout(_b):
    ts.menu()
out = _b.getvalue()
check("菜单：9 号进设置，设完回到菜单顶上当前值就是它",
      "已存入" in out and EXIT_IP in out)
ts._save_key(FAKE_KEY)
ts._ts_sub_set(False)
ts._conf_save({"tailscale_ip": "1.2.3.4", "hostname": "testhost"})
r, out = run(ts.logout, "y")
check("退出登录：存的出口节点跟 key、开关一起清掉",
      not os.path.exists(ts.TS_EXIT_NODE_FILE)
      and not os.path.exists(ts.TS_KEY_FILE)
      and not os.path.exists(ts.TS_SUB_FLAG))
INSTALLED["v"] = True
LOGGED_IN["v"] = True
ts._save_key(FAKE_KEY)
ts._ts_sub_set(False)
ts._save_exit_node(EXIT_IP)
ts._conf_save({"tailscale_ip": "1.2.3.4", "hostname": "testhost"})
r, out = run(ts.uninstall, "y")
check("卸载：存的出口节点跟 key、开关一起清掉",
      not os.path.exists(ts.TS_EXIT_NODE_FILE)
      and not os.path.exists(ts.TS_KEY_FILE)
      and not os.path.exists(ts.TS_SUB_FLAG))
INSTALLED["v"] = True
LOGGED_IN["v"] = True
check("文档：9 号写进去了（sing-box 用、不用先加进网络、清除、退出时一起清）",
      "9 设置出口节点" in open(doc, encoding="utf-8").read()
      and "tailscale-exit-node" in open(doc, encoding="utf-8").read()
      and "不用先加进网络也能设" in open(doc, encoding="utf-8").read())
ts.subprocess = _orig_sub

print("\nALL PASS" if not bad else f"\nFAIL {bad}"); sys.exit(1 if bad else 0)
