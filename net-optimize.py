#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# ==============================================================================
# 🚀 Net-Optimize-Ultimate v4.2.1 (Python 重构版)
# v4.2.1 修复：
#   1) 检测到容器运行时(Docker/containerd/podman/k8s)时不再设 vm.overcommit_memory=2。
#      严格提交记账会把 Go 写的容器工具链预留的虚拟地址计入 commit，十几个容器
#      即顶满 CommitLimit，导致物理内存充足却起不来容器、报
#      "write init-p: broken pipe"，且 dmesg 无 OOM 记录，极难排查。
#   （4.5.23 起一律 0：节点自己的 sing-box / xray / AdGuard 也是 Go，1G 机照样顶满、整台卡死。）
# 功能对齐 bash v3.8.1，所有功能 1:1 保留：
#   自动更新(SHA256SUMS 校验) / 低内存临时 swap / dpkg 自愈 / ulimit /
#   BBRv3→BBRv2→bbrplus→BBR 拥塞算法 / fq 队列（BBR 标准搭档）/ RAM 自适应缓冲区 /
#   tcp_mem 动态计算 / sysctl 权威收敛(last-wins override) / rp_filter 逐接口 /
#   conntrack 调优+hashsize=max/4 / 网卡 offload(GRO/GSO/TSO/LRO off/
#   UDP GRO 转发/发送分段卸载) / 中断合并自适应 / WireGuard GRO /
#   RPS/RFS/XPS / CPU performance 调频 / MSS 自动探测+双栈 Clamping /
#   iptables 双后端检测 / conntrack be_liberal / initcwnd 线路自适应 / 按节点画像保留端口 /
#   激进模式 / 游戏 QoS(cake diffserv4→prio+fq_codel) / 自适应 QoS 守护（可选，默认关）/
#   Nginx 官方源+Pin+月度自动升级 / 开机恢复(flock 幂等) /
#   networkd-dispatcher DHCP 续约恢复 initcwnd / netfilter-persistent 兼容
#
# v4.2.0 新增：
#   --reset=完整卸载(原 net-optimize-reset.sh 移植)：清服务/tc/iptables/sysctl/
#   ulimit/conntrack/持久化/initcwnd/cron/脚本本体，恢复被禁用的冲突 sysctl 文件；
#   并修老版 reset 的遗漏——同步剥掉 netfilter-persistent 保存的 mangle 段再
#   save，否则重启后 TCPMSS/DSCP 会被它恢复回来（nat 端口跳跃不受影响）
#
# v4.0.0 重构变化（行为不变，结构变化）：
#   1) 单文件多入口：默认=完整优化；--boot=开机恢复(原 net-optimize-apply)；
#      --daemon=自适应 QoS 守护(原独立 py)；--nginx-upgrade=nginx 装/升(原
#      独立 sh，cron 调用)；--reapply-initcwnd=DHCP 续约钩子；--status=状态报告；
#      --check=完整状态检测(原 net-optimize-check.sh v1.11，v4.1.0 合并)
#   2) 开机恢复与主流程共用同一套函数，不再有两份需要手动同步的逻辑
#   3) iptables 清理/写入/去重收敛为统一助手，行为与 v3.8.0 等价
#   4) 自动更新仅在默认完整优化模式触发（--boot/--daemon 不自更新，更安全）
#
# 用法：
#   python3 <(curl -fsSL https://raw.githubusercontent.com/bgpeer/nodekit/main/net-optimize.py)
#   或落盘后: python3 /usr/local/sbin/net-optimize.py
#   （也可从 bgpeer 管理面板「10 网络优化」一键调用）
# ==============================================================================

import argparse
import atexit
import base64
import fcntl
import glob
import hashlib
import json
import logging
import logging.handlers
import os
import re
import shlex
import shutil
import subprocess
import sys
import termios
import time
import urllib.request
from datetime import datetime, timezone

# 出网请求统一的 User-Agent。原来各脚本各报各的家门（xy-installer / media-stack /
# vps-check / net-optimize / xy-sub），等于主动告诉沿途任何人「这台机器在跑 nodekit」——
# GitHub、jsDelivr、公共反代、ip-api 都看得到。换成最常见的 curl 串：不自报家门，
# 而且脚本里 urllib 和 curl 两条路发出去的请求看起来是一致的，不会一台机器两副面孔。
# 别指望它防指纹：TLS 握手特征、请求头顺序照样能认出是 Python。这一步只是不主动声明身份。
HTTP_UA = "curl/8.5.0"

VERSION = "4.5.29"

SCRIPT_PATH = "/usr/local/sbin/net-optimize.py"
REMOTE_URL = "https://raw.githubusercontent.com/bgpeer/nodekit/main/net-optimize.py"
REMOTE_SHA256SUMS_URL = "https://raw.githubusercontent.com/bgpeer/nodekit/main/SHA256SUMS"

CONFIG_DIR = "/etc/net-optimize"
CONFIG_FILE = f"{CONFIG_DIR}/config"
MODULES_FILE = f"{CONFIG_DIR}/modules.list"
ADAPTIVE_CONF = f"{CONFIG_DIR}/adaptive-qos.conf"
SYSCTL_AUTH_FILE = "/etc/sysctl.d/99-net-optimize.conf"
SYSCTL_OVERRIDE_FILE = "/etc/sysctl.d/zzz-net-optimize-override.conf"
SYSCTL_AUTH_MODE = 0o600     # 里面有保留端口（= 节点端口），只给 root 看
SYSCTL_BACKUP_DIR = f"{CONFIG_DIR}/sysctl-backup"
# 【必须带 net-optimize 前缀】这个文件名以前是通用的 conntrack.conf：别的软件
# 只要也用这个名字，装本模块就会把人家的盖掉，--reset 还会无条件删掉它 ——
# 删的是一个我们可能压根没创建过的文件。其余所有落盘文件都带前缀，就它没带。
CONNTRACK_MODULES_CONF = "/etc/modules-load.d/net-optimize-conntrack.conf"
CONNTRACK_MODULES_CONF_OLD = "/etc/modules-load.d/conntrack.conf"  # 老装机遗留，迁移用
QDISC_MODULES_CONF = "/etc/modules-load.d/net-optimize-qdisc.conf"   # 队列 / 拥塞算法模块开机就加载
# 老 bash 版的三个脚本：Python 版早就不调它们了（开机恢复 / 守护 / 主脚本都是 SCRIPT_PATH）
LEGACY_BASH = ("/usr/local/sbin/net-optimize-apply",
               "/usr/local/sbin/net-optimize-adaptive-qos",
               "/usr/local/sbin/net-optimize-ultimate.sh")
# 删它们之前看这些地方有没有谁还写着它们的路径（systemd 单元 / drop-in、cron、网卡钩子、rc.local）
LEGACY_REFS = ("/etc/systemd/system/*", "/etc/systemd/system/*/*", "/etc/cron.d/*", "/etc/crontab",
               "/var/spool/cron/crontabs/*", "/etc/networkd-dispatcher/*/*", "/etc/rc.local")
BOOT_SERVICE = "net-optimize"
ADAPTIVE_QOS_SERVICE = "net-optimize-adaptive-qos"
NGINX_LOG = "/var/log/nginx-auto-upgrade.log"
PYTHON_BIN = shutil.which("python3") or "/usr/bin/python3"

SYSCTL_KEYS = [
    "net.core.default_qdisc",
    "net.ipv4.tcp_congestion_control",
    "net.ipv4.tcp_mtu_probing",
    "net.core.rmem_default",
    "net.core.wmem_default",
    "net.core.rmem_max",
    "net.core.wmem_max",
    "net.ipv4.tcp_rmem",
    "net.ipv4.tcp_wmem",
    "net.ipv4.udp_rmem_min",
    "net.ipv4.udp_wmem_min",
    "net.ipv4.udp_mem",
    "net.netfilter.nf_conntrack_max",
    "net.netfilter.nf_conntrack_udp_timeout",
    "net.netfilter.nf_conntrack_udp_timeout_stream",
    "net.netfilter.nf_conntrack_tcp_be_liberal",
]

V4_CMDS = ["iptables", "iptables-legacy", "iptables-nft"]
V6_CMDS = ["ip6tables", "ip6tables-legacy", "ip6tables-nft"]


# === 全局配置开关（环境变量，与 bash 版同名同默认值）===
def _env(name, default):
    return os.environ.get(name, default)


def _flag(name, default="1"):
    return _env(name, default) == "1"


def _cfg_file_get(key, default=""):
    """在 Cfg 之前读 /etc/net-optimize/config 里的一项（read_text 这时还没定义）。
       「自适应切换开没开」要在脚本一加载就知道：整套运行第一步 clean_old_config 会删掉这个文件，
       跑完再写回；菜单开关、开机恢复也都靠它。"""
    try:
        with open(CONFIG_FILE) as f:
            for line in f:
                k, _, v = line.strip().partition("=")
                if k.strip() == key:
                    return v.strip()
    except OSError:
        pass
    return default


class Cfg:
    ENABLE_FQ_PIE = _flag("ENABLE_FQ_PIE", "0")   # 默认 fq（BBR 标准搭档）；要 fq_pie 显式 ENABLE_FQ_PIE=1
    ENABLE_MTU_PROBE = _env("ENABLE_MTU_PROBE", "1")
    ENABLE_MSS_CLAMP = _flag("ENABLE_MSS_CLAMP")
    MSS_USER_SET = "MSS_VALUE" in os.environ  # 用户显式指定 MSS 时跳过自动探测
    MSS_VALUE = int(_env("MSS_VALUE", "1452"))
    MSS_AUTO = _flag("MSS_AUTO")
    ENABLE_CONNTRACK_TUNE = _flag("ENABLE_CONNTRACK_TUNE")
    NFCT_MAX = int(_env("NFCT_MAX", "262144"))
    ENABLE_NGINX_REPO = _flag("ENABLE_NGINX_REPO")
    SKIP_APT = _flag("SKIP_APT", "0")
    APPLY_AT_BOOT = _flag("APPLY_AT_BOOT")
    RP_FILTER = _env("RP_FILTER", "2")  # 0=关闭 1=严格 2=松散
    ENABLE_NIC_OFFLOAD = _flag("ENABLE_NIC_OFFLOAD")
    ENABLE_RPS_RFS = _flag("ENABLE_RPS_RFS")
    ENABLE_IPV6_MSS = _flag("ENABLE_IPV6_MSS")
    ENABLE_INITCWND = _flag("ENABLE_INITCWND")
    TCP_NOTSENT_LOWAT = _env("TCP_NOTSENT_LOWAT", "4096")
    # 保留端口（从临时端口池摘掉，出站连接不会占走）：默认按节点画像算（见 reserved_plan）；
    # 显式给了 RESERVED_PORTS 就照它（空 = 不保留），跑完记进 config，之后节点变了也不按画像改。None = 没给
    RESERVED_PORTS = _env("RESERVED_PORTS", None)
    AGGRESSIVE_MODE = _flag("AGGRESSIVE_MODE", "0")
    ENABLE_GAME_QOS = _flag("ENABLE_GAME_QOS")
    # 自适应切换（守护进程）：仓库主人 10/25 同意改成可选、默认关——服务端出口网卡几乎不是瓶颈，
    # 本机队列基本是空的，每隔几秒切 cake/prio 收益很小，还多挂一个常驻进程。
    # ADAPTIVE_PREF = 用户的选择（环境变量显式给了以它为准，否则看菜单开关记在 config 的
    # ADAPTIVE_DAEMON，没有 = 关）；ADAPTIVE_QOS = 这一趟真跑不跑（固定档会在下面压成 False，
    # 但不改 PREF——切到「3 固定 cake」再切回来，开关还在）。
    ADAPTIVE_PREF = (_env("ADAPTIVE_QOS", "0") == "1") if "ADAPTIVE_QOS" in os.environ \
        else _cfg_file_get("ADAPTIVE_DAEMON", "0") == "1"
    ADAPTIVE_QOS = ADAPTIVE_PREF
    ADAPTIVE_QOS_MODE = _env("ADAPTIVE_QOS_MODE", "adaptive")  # adaptive / fixed_cake / fixed_burst
    ADAPTIVE_QOS_THRESHOLD = int(_env("ADAPTIVE_QOS_THRESHOLD", "10485760"))
    ADAPTIVE_QOS_INTERVAL = int(_env("ADAPTIVE_QOS_INTERVAL", "2"))
    ADAPTIVE_QOS_COOLDOWN = int(_env("ADAPTIVE_QOS_COOLDOWN", "10"))
    ENABLE_CPU_GOVERNOR = _flag("ENABLE_CPU_GOVERNOR")
    ENABLE_XPS = _flag("ENABLE_XPS")
    ENABLE_IRQ_COALESCING = _flag("ENABLE_IRQ_COALESCING")
    ENABLE_WG_OPT = _flag("ENABLE_WG_OPT")
    RAM_ADAPTIVE_BUFFERS = _flag("RAM_ADAPTIVE_BUFFERS")


# fixed_cake 模式：强制关闭自适应守护，走 setup_game_qos 固定 cake
if Cfg.ADAPTIVE_QOS_MODE == "fixed_cake":
    Cfg.ADAPTIVE_QOS = False
# fixed_burst 模式：纯暴力发包——固定 fq + 激进参数抢带宽，不切 cake、不起守护（4.5.17 起底层由 pfifo_fast 换成 fq）
elif Cfg.ADAPTIVE_QOS_MODE == "fixed_burst":
    Cfg.ADAPTIVE_QOS = False
    Cfg.AGGRESSIVE_MODE = True
    Cfg.ENABLE_GAME_QOS = False

FINAL_CC = ""
FINAL_QDISC = ""


# === 核心工具函数 ===
def run(cmd, timeout=15, env_extra=None, text_input=None):
    """执行命令（列表或字符串，字符串按 shlex 拆分，不走 shell）。永不抛异常。"""
    if isinstance(cmd, str):
        cmd = shlex.split(cmd)
    env = None
    if env_extra:
        env = dict(os.environ)
        env.update(env_extra)
    try:
        return subprocess.run(cmd, capture_output=True, text=True,
                              timeout=timeout, env=env, input=text_input)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", "timeout")
    except FileNotFoundError:
        return subprocess.CompletedProcess(cmd, 127, "", "command not found")
    except Exception as e:  # noqa
        return subprocess.CompletedProcess(cmd, 1, "", str(e))


def sh(cmdline, timeout=30, env_extra=None):
    """确需 shell 管道时使用。"""
    env = None
    if env_extra:
        env = dict(os.environ)
        env.update(env_extra)
    try:
        return subprocess.run(cmdline, shell=True, capture_output=True,
                              text=True, timeout=timeout, env=env)
    except Exception as e:  # noqa
        return subprocess.CompletedProcess(cmdline, 1, "", str(e))


def apt(args, timeout=900):
    # 配置文件被改过、包里又带了新版（nginx.conf 是节点脚本改过的，换源装 nginx 时必遇）：dpkg 会停下来问
    # Y/N 等人回答（10/29 GCP 手动换主线版就卡在这）。没人答的时候一律保留现有的——选新版的话 443 分流那段没了。
    return run(["apt-get", "-o", "Dpkg::Options::=--force-confdef", "-o", "Dpkg::Options::=--force-confold"] + args,
               timeout=timeout, env_extra={"DEBIAN_FRONTEND": "noninteractive"})


def have_cmd(name):
    return shutil.which(name) is not None


def echo(msg=""):
    print(msg, flush=True)


def logger_msg(msg):
    run(["logger", "-t", "net-optimize", msg], timeout=5)


def read_text(path, default=""):
    try:
        with open(path) as f:
            return f.read()
    except Exception:  # noqa
        return default


def write_text(path, content, mode=0o644, exe=False):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w") as f:
        f.write(content)
    os.chmod(path, 0o755 if exe else mode)


def write_proc(path, value):
    try:
        with open(path, "w") as f:
            f.write(str(value))
        return True
    except Exception:  # noqa
        return False


def require_root():
    if os.geteuid() != 0:
        echo("❌ 请使用 root 用户运行")
        sys.exit(1)


def has_sysctl_key(key):
    return os.path.exists("/proc/sys/" + key.replace(".", "/"))


def get_sysctl(key):
    r = run(["sysctl", "-n", key], timeout=5)
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else "N/A"


def set_sysctl(key, value):
    return run(["sysctl", "-w", f"{key}={value}"], timeout=5).returncode == 0


BBR_VERSION_FILE = "/sys/module/tcp_bbr/version"


def cc_label(cc):
    """屏上显示用：bbr 带上版本。Google v3 补丁（XanMod 等）的 tcp_bbr 有 version 文件（值 3），
    原厂内核的 v1 没有这个文件，就只显示 bbr。写进 sysctl 文件的仍是纯名字。"""
    v = read_text(BBR_VERSION_FILE).strip() if cc == "bbr" else ""
    return f"{cc}（v{v}）" if v else cc


def detect_distro():
    osr, did, codename = read_text("/etc/os-release"), "unknown", "unknown"
    m = re.search(r'^ID=["\']?([^"\'\n]+)', osr, re.M)
    if m:
        did = m.group(1)
    m = re.search(r'^VERSION_CODENAME=["\']?([^"\'\n]+)', osr, re.M)
    if not m:
        m = re.search(r'^UBUNTU_CODENAME=["\']?([^"\'\n]+)', osr, re.M)
    if m:
        codename = m.group(1)
    return did, codename


def meminfo_kb(field):
    m = re.search(rf"^{field}:\s+(\d+)", read_text("/proc/meminfo"), re.M)
    return int(m.group(1)) if m else 0


# === config 键值持久化（/etc/net-optimize/config，KEY=VAL）===
def config_read():
    cfg = {}
    for line in read_text(CONFIG_FILE).splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, _, v = line.partition("=")
            cfg[k.strip()] = v.strip()
    return cfg


def config_set(key, value, only_if_exists=False):
    if only_if_exists and not os.path.exists(CONFIG_FILE):
        return
    cfg = config_read()
    cfg[key] = str(value)
    write_text(CONFIG_FILE, "".join(f"{k}={v}\n" for k, v in cfg.items()))


# === iptables 统一助手（清理 / 写入 / 去重 / 计数）===
def ipt_rules(cmd, table="mangle", chain="POSTROUTING"):
    r = run([cmd, "-w", "2", "-t", table, "-S", chain], timeout=5)
    return r.stdout.splitlines() if r.returncode == 0 else []


def ipt_del_rule(cmd, rule, table="mangle"):
    parts = shlex.split(rule.replace("-A ", "-D ", 1))
    return run([cmd, "-w", "2", "-t", table] + parts, timeout=5).returncode == 0


def ipt_clear(cmds, pattern, table="mangle", chain="POSTROUTING", max_rounds=80):
    """把所有指定后端里匹配 pattern 的规则清空（等价 _nopt_clear_all_tcpmss 等）。"""
    rx = re.compile(pattern)
    for cmd in cmds:
        if not have_cmd(cmd):
            continue
        for _ in range(max_rounds):
            hits = [l for l in ipt_rules(cmd, table, chain) if rx.search(l)]
            if not hits:
                break
            for rule in hits:
                ipt_del_rule(cmd, rule, table)


def ipt_dedup(cmd, pattern, keep=1, table="mangle", chain="POSTROUTING"):
    """匹配 pattern 的规则只保留 keep 条（等价 _nopt_dedup_rules）。"""
    if not cmd or not have_cmd(cmd):
        return
    rx = re.compile(pattern)
    for _ in range(20):
        hits = [l for l in ipt_rules(cmd, table, chain) if rx.search(l)]
        if len(hits) <= keep:
            break
        if not ipt_del_rule(cmd, hits[0], table):
            break


def ipt_count(cmd, pattern, table="mangle", chain="POSTROUTING"):
    rx = re.compile(pattern)
    return len([l for l in ipt_rules(cmd, table, chain) if rx.search(l)])


def ipt_add(cmd, args, iface=None, table="mangle", chain="POSTROUTING"):
    base = [cmd, "-w", "2", "-t", table, "-A", chain]
    if iface and iface != "unknown":
        base += ["-o", iface]
    return run(base + args, timeout=5).returncode == 0


PAT_TCPMSS = r"TCPMSS"
PAT_EF = r"0x2e|dscp-class EF|set-dscp 46"
PAT_AF41 = r"0x22|dscp-class AF41|set-dscp 34"
# 本脚本自己写过的 mangle 规则（TCPMSS clamp + 老版本 DSCP 打标）：清理时只按这个特征删，
# 绝不用 -F 整表 flush、也别整段剥持久化文件——别的软件的 mangle 规则不能动。
PAT_OWN_MANGLE = r"TCPMSS|DSCP"
# MSS 探测用的 ping 载荷（+28 = MTU）：1500 裸线路 / 1480 PPPoE / 1452 / 1420 WG·隧道 /
# 1380 / 1320 / 1280（IPv6 最小 MTU）。探到 1280 才停，免得更小 MTU 的路径全失败后兜底往大了报。
MSS_PROBE_SIZES = (1472, 1452, 1424, 1392, 1352, 1292, 1252)
# 探测全失败时的保守兜底 MSS：最小探测 MTU 1280 - 40。路径 MTU 未知时只许往小了报——
# 报大了（旧默认值 1452 等于认定 MTU 1492）会直接黑洞，报小了最多每个包少装一点。
MSS_FALLBACK = 1240
PAT_DSCP = r"DSCP"


def detect_ipt_backend():
    """检测 iptables 实际可用后端（快速路径 legacy 警告 + 试写验证）。"""
    if have_cmd("iptables"):
        r = run(["iptables", "-t", "mangle", "-S", "POSTROUTING"], timeout=5)
        warn = (r.stdout or "") + (r.stderr or "")
        if re.search(r"iptables-legacy", warn, re.I) and have_cmd("iptables-legacy"):
            return "iptables-legacy"

        test_rule = ["-p", "tcp", "--tcp-flags", "SYN,RST", "SYN",
                     "-j", "TCPMSS", "--set-mss", "9999"]
        # 先清掉上次试写中途被杀留下的残渣：不先清，残渣会让下面的计数误以为这次试写
        # 成功、把后端认错；而且残渣本身就是一条 MSS 9999 的活规则。
        # （正常跑完也会清；开机恢复 / 整套运行 / --reset 清全部 TCPMSS 时同样带走它。）
        for _c in ("iptables", "iptables-legacy"):
            if have_cmd(_c):
                run([_c, "-t", "mangle", "-D", "POSTROUTING"] + test_rule, timeout=5)
        run(["iptables", "-t", "mangle", "-A", "POSTROUTING"] + test_rule, timeout=5)
        cnt = ipt_count("iptables", r"set-mss 9999")
        # 清理测试规则（所有后端都清）
        run(["iptables", "-t", "mangle", "-D", "POSTROUTING"] + test_rule, timeout=5)
        if have_cmd("iptables-legacy"):
            run(["iptables-legacy", "-t", "mangle", "-D", "POSTROUTING"] + test_rule, timeout=5)
        if cnt >= 1:
            return "iptables"

        if have_cmd("iptables-legacy"):
            run(["iptables-legacy", "-t", "mangle", "-A", "POSTROUTING"] + test_rule, timeout=5)
            cnt = ipt_count("iptables-legacy", r"set-mss 9999")
            run(["iptables-legacy", "-t", "mangle", "-D", "POSTROUTING"] + test_rule, timeout=5)
            if cnt >= 1:
                return "iptables-legacy"
        return "iptables"

    if have_cmd("iptables-legacy"):
        return "iptables-legacy"
    if have_cmd("iptables-nft"):
        return "iptables-nft"
    return ""


def ip6_cmd_for(ipt_backend):
    if ipt_backend == "iptables-legacy" and have_cmd("ip6tables-legacy"):
        return "ip6tables-legacy"
    if have_cmd("ip6tables"):
        return "ip6tables"
    return ""


def saved_ipt_backend():
    """优先复用 config 里记录的后端，避免重复试写干扰。"""
    b = config_read().get("IPT_BACKEND", "")
    if b and have_cmd(b):
        return b
    return detect_ipt_backend()


def detect_outbound_iface():
    for args in (["ip", "-4", "route", "get", "1.1.1.1"],
                 ["ip", "-6", "route", "get", "2001:4860:4860::8888"]):
        r = run(args, timeout=5)
        m = re.search(r"\bdev\s+(\S+)", r.stdout)
        if m:
            return m.group(1)
    # 默认路由：main 表，再兜 all 表（防策略路由/fwmark 把默认路由挪出 main）
    for args in (["ip", "route", "show", "default"],
                 ["ip", "route", "show", "default", "table", "all"]):
        r = run(args, timeout=5)
        m = re.search(r"^default\s.*?\bdev\s+(\S+)", r.stdout, re.M)
        if m:
            return m.group(1)
    # 不 fork 的兜底：直接读 /proc/net/route —— 内存紧张 ip 起不来、或 ip 缺失时也能用。
    # 字段：Iface Destination Gateway …（16 进制），默认路由 Destination=00000000。真机（GCP 1G 机）
    # OOM 时上面的 ip 全空，就靠这条把出口网卡找回来，别让 offload/RPS/MSS/QoS 整步跳过。
    for line in read_text("/proc/net/route").splitlines()[1:]:
        f = line.split()
        if len(f) >= 2 and f[1] == "00000000":
            return f[0]
    # 最后一招：挑一张 UP、非 lo、非虚拟/隧道的网卡（单网卡 VPS 必中，多网卡也强过整步跳过）
    try:
        for nic in sorted(os.listdir("/sys/class/net")):
            if nic == "lo" or nic.startswith(("docker", "veth", "br-", "virbr",
                                              "tun", "tap", "wg", "sing", "utun")):
                continue
            if read_text(f"/sys/class/net/{nic}/operstate").strip() in ("up", "unknown"):
                return nic
    except OSError:
        pass
    return ""


def strip_route_params(route):
    for pat in (r" initcwnd \d+", r" initrwnd \d+", r" expires \d+sec",
                r" hoplimit \d+", r" pref [a-z]+"):
        route = re.sub(pat, "", route)
    return route


# === 自动更新（SHA256SUMS 校验，仅默认完整模式触发）===
def _mirror_urls(url):
    """raw.githubusercontent 常被限流(429)，补 jsDelivr 镜像兜底（raw 优先，最新鲜）。"""
    urls = [url]
    m = re.match(r"https://raw\.githubusercontent\.com/([^/]+)/([^/]+)/([^/]+)/(.+)", url)
    if m:
        o, repo, br, path = m.groups()
        urls.append(f"https://cdn.jsdelivr.net/gh/{o}/{repo}@{br}/{path}")
        urls.append(f"https://fastly.jsdelivr.net/gh/{o}/{repo}@{br}/{path}")
    return urls


def fetch_url(url, timeout=10):
    for u in _mirror_urls(url):
        try:
            req = urllib.request.Request(u, headers={"User-Agent": HTTP_UA})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except Exception:  # noqa
            continue
    return None


def _bust(url):
    """给 URL 加时间戳破 CDN 缓存，每次都从源站取最新。主脚本 ensure_remote_script 一直这么做；
       net-optimize 自更新以前漏了——新版合并后 raw 边缘/jsDelivr（@main 缓存约 12h）可能还是旧副本，
       自更新拿到旧的就自以为已是最新、一直卡在旧版。两个文件都破缓存，保证脚本和 SHA256SUMS 口径一致。"""
    return f"{url}{'&' if '?' in url else '?'}_t={int(time.time())}"

def _vt(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or ""))

def _remote_ver(text):
    m = re.search(r'^VERSION\s*=\s*"([^"]+)"', text, re.M)
    return m.group(1) if m else ""

def auto_update(argv):
    data = fetch_url(_bust(REMOTE_URL))
    if not data:
        return
    # 只升不降：raw 被限流(429)回落 jsDelivr（@main 缓存约 12h）时可能拿到旧副本——
    # auto_update 原来只比哈希、不比版本，会把正在跑的新版 execv 降级回旧版（菜单就显示旧版本号）。
    # 拉到的版本号 ≤ 正在跑的这份，就什么都不动（SHA256SUMS 校验仍保留，防篡改）。
    newv = _remote_ver(data.decode(errors="replace"))
    if newv and _vt(newv) <= _vt(VERSION):
        return
    remote_hash = hashlib.sha256(data).hexdigest()
    local_hash = ""
    if os.path.isfile(SCRIPT_PATH):
        try:
            with open(SCRIPT_PATH, "rb") as f:
                local_hash = hashlib.sha256(f.read()).hexdigest()
        except OSError:
            pass
    if remote_hash == local_hash:
        return

    sums = fetch_url(_bust(REMOTE_SHA256SUMS_URL))
    if not sums:
        echo("⚠️ 无法获取 SHA256SUMS，跳过自动更新（安全策略）")
        return
    expected = ""
    for line in sums.decode(errors="replace").splitlines():
        if re.search(r"(^|\s)net-optimize\.py$", line.strip()):
            expected = line.split()[0]
            break
    if not expected:
        echo("⚠️ SHA256SUMS 中未找到脚本条目，跳过自动更新")
        return
    if remote_hash != expected:
        echo("❌ 远程脚本 SHA256 校验失败（可能被篡改，或镜像缓存未同步），拒绝更新")
        echo(f"  期望: {expected}")
        echo(f"  实际: {remote_hash}")
        return

    echo("🌀 检测到新版本（SHA256 校验通过），正在更新...")
    tmp = SCRIPT_PATH + ".tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    os.chmod(tmp, 0o755)
    os.replace(tmp, SCRIPT_PATH)
    os.environ["NETOPT_JUST_UPDATED"] = "1"     # 告诉换上来的新版：刚换过（月度自更新要据此重启 QoS 守护进程）
    os.execv(PYTHON_BIN, [PYTHON_BIN, SCRIPT_PATH] + argv)


def self_install():
    """python3 <(curl ...) 运行时 __file__ 是 /dev/fd/*，允许失败。"""
    try:
        src = os.path.abspath(__file__)
        if os.path.isfile(src) and src != SCRIPT_PATH:
            shutil.copyfile(src, SCRIPT_PATH)
            os.chmod(SCRIPT_PATH, 0o755)
    except Exception:  # noqa
        pass


# === 低内存环境保障：<2GB 且无 swap 自动建 512MB 临时 swap ===
def _path_fstype(path):
    """path 所在挂载点的文件系统类型（读 /proc/mounts 取最长前缀匹配）；读不到返回 ''。"""
    try:
        p, best, fstype = os.path.abspath(path), "", ""
        for line in read_text("/proc/mounts").splitlines():
            parts = line.split()
            if len(parts) < 3:
                continue
            mnt, typ = parts[1], parts[2]
            pre = mnt if mnt.endswith("/") else mnt + "/"
            if (p == mnt or p.startswith(pre)) and len(mnt) >= len(best):
                best, fstype = mnt, typ
        return fstype
    except Exception:  # noqa
        return ""

def ensure_swap():
    # swap 文件必须落在真磁盘上。/tmp 在新版系统（如 ubuntu resolute）常是 tmpfs（内存盘）：
    # 往 tmpfs 写 512MB 只会把本就紧张的内存吃光、swapon 还会被拒，等于帮倒忙——真机 1G 谷歌机
    # 装 nginx 时 OOM 卡死、reboot 都起不来，就栽在这。落 /var（根分区），先排除内存盘、
    # 再确认磁盘够放，否则宁可不建（继续运行，不要把内存越兜越少）。
    swap_file = "/var/.net-optimize-swap"
    total_kb = meminfo_kb("MemTotal") or 4194304
    swap_kb = meminfo_kb("SwapTotal")
    if total_kb >= 2097152 or swap_kb > 0:
        return
    echo(f"⚠️ 内存 {total_kb}KB 且无 swap，自动创建 512MB 临时 swap...")
    if _path_fstype(swap_file) in ("tmpfs", "ramfs", "overlay", "overlayfs"):
        echo("  ℹ️ 可用分区是内存盘，建 swap 反更吃内存，跳过（继续运行）")
        return
    try:
        st = os.statvfs(os.path.dirname(swap_file))
        if st.f_bavail * st.f_frsize < 720 * 1024 * 1024:   # 512MB swap + ~200MB 余量
            echo("  ℹ️ 磁盘空间不足，跳过临时 swap（继续运行）")
            return
    except OSError:
        pass
    ok = (run(["dd", "if=/dev/zero", f"of={swap_file}", "bs=1M", "count=512",
               "status=none"], timeout=120).returncode == 0)
    if ok:
        os.chmod(swap_file, 0o600)
        ok = run(["mkswap", swap_file], timeout=30).returncode == 0 \
            and run(["swapon", swap_file], timeout=30).returncode == 0
    if ok:
        echo("  ✅ 临时 swap 已启用")

        def _cleanup():
            run(["swapoff", swap_file], timeout=30)
            try:
                os.remove(swap_file)
            except Exception:  # noqa
                pass
        atexit.register(_cleanup)
    else:
        try:
            os.remove(swap_file)
        except Exception:  # noqa
            pass
        echo("  ℹ️ swap 创建失败，继续运行")


# === dpkg 状态自愈 ===
def check_dpkg_clean():
    if not have_cmd("dpkg"):
        return
    broken = run(["dpkg", "--audit"], timeout=60).stdout.strip()
    if not broken:
        return
    echo("⚠️ 检测到 dpkg 状态异常，正在自动修复...")

    # 第一轮：常规修复
    run(["dpkg", "--configure", "-a"], timeout=600,
        env_extra={"DEBIAN_FRONTEND": "noninteractive"})
    apt(["--fix-broken", "install", "-y"])
    broken = run(["dpkg", "--audit"], timeout=60).stdout.strip()
    if not broken:
        echo("✅ dpkg 自动修复完成")
        return

    # 第二轮：仅移除 dpkg --audit 报告的异常包（跳过系统关键包）
    echo("⚠️ 常规修复失败，仅移除 dpkg --audit 报告的异常包...")
    critical = {"apt", "bash", "coreutils", "dpkg", "libc6", "systemd",
                "util-linux", "base-files", "base-passwd", "dash"}
    pkgs = set()
    for line in broken.splitlines():
        if line.startswith(" "):
            parts = line.split()
            if parts:
                pkgs.add(parts[0])
    for pkg in sorted(pkgs):
        if pkg in critical:
            echo(f"  ⚠️ 跳过系统关键包: {pkg}")
            continue
        echo(f"  🔧 强制移除: {pkg}")
        run(["dpkg", "--remove", "--force-remove-reinstreq", pkg], timeout=120)

    apt(["--fix-broken", "install", "-y"])
    apt(["autoremove", "-y"])
    if run(["dpkg", "--audit"], timeout=60).stdout.strip():
        echo("❌ dpkg 自动修复失败，请手动处理后重试")
        sys.exit(1)
    echo("✅ dpkg 异常包已清理，环境恢复正常")


# === 内核模块：编没编进去 / 加载 / 缺文件补装 ===
def kernel_has(sym):
    """这台内核编没编进某项：'y' 编进内核 / 'm' 是模块 / 'n' 没编 / '' 看不出来（读不到配置，容器里常见）。
       读 /boot/config-<内核版本>（Debian / Ubuntu 装内核时带的）。配置里根本没出现的也是没编（依赖没开就不列）。"""
    txt = read_text(f"/boot/config-{_uname().release}")
    if not txt:
        return ""
    m = re.search(rf"^CONFIG_{sym}=([ym])$", txt, re.M)
    return m.group(1) if m else "n"


def ensure_kmod(mod, sym=""):
    """加载内核模块 mod（编进内核的 modprobe 也返回成功）。编成了模块、文件却不在（Ubuntu 有的拆在
       linux-modules-extra 里）就装一次再试——尊重 SKIP_APT，仓库里没这个包不白跑 apt。
       内核压根没编进去（sym 查得出来）装什么都没用，直接 False。"""
    if run(["modprobe", mod], timeout=10).returncode == 0:
        return True
    if (sym and kernel_has(sym) == "n") or Cfg.SKIP_APT or not have_cmd("apt-get"):
        return False
    pkg = f"linux-modules-extra-{_uname().release}"
    if not _apt_candidate(pkg):
        return False
    echo(f"  ℹ️ {mod} 模块不在，装 {pkg} 再试...")
    apt(["install", "-y", "-qq", pkg])
    return run(["modprobe", mod], timeout=10).returncode == 0


def persist_net_modules():
    """选定的队列 / 拥塞算法模块开机就加载：systemd-modules-load 排在 systemd-sysctl 前面，
       default_qdisc=fq 一设模块就在，不靠内核临场去找。只写内核里真有的（编进内核的也行）——
       没有的写进去，systemd-modules-load 开机会报失败。"""
    mods = []
    if FINAL_QDISC in ("fq", "fq_pie", "pie", "fq_codel"):
        mods.append(f"sch_{FINAL_QDISC}")
    if FINAL_CC.startswith("bbr"):
        mods.append(f"tcp_{FINAL_CC}")
    mods = [m for m in mods if run(["modprobe", "-n", "-q", m], timeout=10).returncode == 0]
    if mods:
        write_text(QDISC_MODULES_CONF, "# Net-Optimize: 队列 / 拥塞算法模块\n" + "".join(f"{m}\n" for m in mods))
        echo(f"  ✅ 开机自动加载：{' '.join(mods)}")
    else:
        _rm(QDISC_MODULES_CONF)


# === conntrack / qdisc 可用性探测 ===
def conntrack_available():
    if has_sysctl_key("net.netfilter.nf_conntrack_max"):
        return True
    if os.path.isdir("/proc/sys/net/netfilter") and \
            glob.glob("/proc/sys/net/netfilter/nf_conntrack*"):
        return True
    return os.path.isfile("/proc/net/nf_conntrack")


def try_set_qdisc(q):
    if not has_sysctl_key("net.core.default_qdisc"):
        return False
    return set_sysctl("net.core.default_qdisc", q)


# === Sysctl 权威收敛（避免多脚本互相覆盖）===
def sysctl_file_hits_keys(path):
    content = read_text(path)
    for k in SYSCTL_KEYS:
        if re.search(rf"^\s*{re.escape(k)}\s*=", content, re.M):
            return True
    return False


DISABLED_MARK = "# net-optimize disabled: "


def neutralize_sysctl_conflicts(path):
    """只把冲突的那几行注释掉，文件里其余设置原样保留。

    【为什么不再整份禁用】上一版命中任一 SYSCTL_KEYS 就把整个文件改名禁用。可那些
    文件里往往还有别的东西 —— kernel.*、fs.inotify.*、容器或 K8s 的调优 —— 一起被
    关掉了，而且屏上只说"已禁用某文件"，没人看得出顺带关了什么。装个网络优化顺手
    关掉别人半个 sysctl 配置，代价远大于收益。

    【而且整份禁用本来就是多余的】last-wins 已经由 zzz-net-optimize-override.conf
    保证（zzz- 在 /etc/sysctl.d 里排最后），收敛的第 4 步还会逐个 write_proc 强制
    落地兜底。禁用整个文件解决不了任何这两步解决不了的问题。

    改动前照旧整份备份到 SYSCTL_BACKUP_DIR，--reset 时按标记逐行还原。
    """
    if not os.path.isfile(path) or not sysctl_file_hits_keys(path):
        return
    content = orig = read_text(path)
    hit_keys = []
    for k in SYSCTL_KEYS:
        new_content, n = re.subn(rf"^(\s*{re.escape(k)}\s*=.*)$",
                                 DISABLED_MARK + r"\1", content, flags=re.M)
        if n:
            content = new_content
            hit_keys.append(k)
    if content == orig:
        return
    os.makedirs(SYSCTL_BACKUP_DIR, exist_ok=True)
    ts = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    shutil.copy2(path, f"{SYSCTL_BACKUP_DIR}/{os.path.basename(path)}.bak-{ts}")
    write_text(path, content)
    echo(f"🧯 冲突 sysctl 文件：{path}")
    # 【把注释掉了哪几行说出来】整份禁用那版只说"已禁用"，看不出动了什么
    echo(f"  ✅ 已注释掉冲突项（文件其余设置保留）：{', '.join(hit_keys)}")


def converge_sysctl_authority():
    echo(f"🧠 收敛 sysctl 权威（以 {SYSCTL_AUTH_FILE} 为准，保证 last-wins）...")
    if not os.path.isfile(SYSCTL_AUTH_FILE):
        echo(f"⚠️ 未发现：{SYSCTL_AUTH_FILE}，跳过")
        return

    main_content = read_text(SYSCTL_AUTH_FILE)
    want = {}
    for k in SYSCTL_KEYS:
        vals = re.findall(rf"^\s*{re.escape(k)}\s*=\s*(.+?)\s*$", main_content, re.M)
        vals = [v for v in vals if not v.startswith("#")]
        if vals:
            want[k] = vals[-1]
    if not want:
        echo(f"⚠️ {SYSCTL_AUTH_FILE} 未解析到关键项，跳过")
        return

    # 1) 生成 override（最后加载，保证 last-wins）
    lines = ["# Net-Optimize: override to guarantee last-wins",
             f"# Generated: {datetime.now(timezone.utc).strftime('%F %T UTC')}"]
    lines += [f"{k} = {want[k]}" for k in SYSCTL_KEYS if k in want]
    write_text(SYSCTL_OVERRIDE_FILE, "\n".join(lines) + "\n")
    echo(f"✅ 写入 override：{SYSCTL_OVERRIDE_FILE}")

    # 【先把老版整份禁用的文件放回来】4.3.0 之前命中冲突就把整个文件改名禁用，
    # 里面无关的设置（kernel.* / fs.* / 容器调优）也跟着失效了。新版既然只注释冲突行，
    # 就该顺手把它们放回来 —— 否则用户「跑一次网络优化」并不能真的对上，得先卸载
    # 再装一遍才行，而没人会想到要这么做。放回来之后走下面同一套逐行注释。
    for f in sorted(glob.glob("/etc/sysctl.d/*.disabled-by-net-optimize-*")):
        orig = re.sub(r"\.disabled-by-net-optimize-.*$", "", f)
        if os.path.isfile(orig):
            _rm(f)                      # 原名已经有文件了，这份是残留
            continue
        os.rename(f, orig)
        echo(f"🔁 老版整份禁用的文件已放回：{orig}")
        echo("  （下面只会注释掉冲突那几行，文件里其余设置恢复生效）")

    # 2) 注释掉 /etc/sysctl.d 里的冲突项（保留 main + override，也保留别人文件的其余设置）
    for f in sorted(glob.glob("/etc/sysctl.d/*.conf")):
        if f in (SYSCTL_AUTH_FILE, SYSCTL_OVERRIDE_FILE):
            continue
        neutralize_sysctl_conflicts(f)

    # 3) /etc/sysctl.conf 冲突项注释掉
    if os.path.isfile("/etc/sysctl.conf"):
        content, hit = read_text("/etc/sysctl.conf"), False
        for k in SYSCTL_KEYS:
            new = re.sub(rf"^\s*({re.escape(k)}\s*=.*)$",
                         DISABLED_MARK + r"\1", content, flags=re.M)
            if new != content:
                content, hit = new, True
        if hit:
            write_text("/etc/sysctl.conf", content)
            echo("✅ 已削弱冲突：/etc/sysctl.conf")

    # 4) 立即落地 + 验证（跳过可能由外部内核脚本管控的 qdisc/cc）
    run(["sysctl", "--system"], timeout=60)
    for k, v in want.items():
        set_sysctl(k, v)
        if k in ("net.core.default_qdisc", "net.ipv4.tcp_congestion_control"):
            continue
        actual = re.sub(r"\s+", " ", get_sysctl(k)).strip()
        expected = re.sub(r"\s+", " ", v).strip()
        if actual != expected:
            proc_path = "/proc/sys/" + k.replace(".", "/")
            if write_proc(proc_path, v):
                echo(f"  ⚠️ {k} 被外部覆盖，已强制恢复")
    echo("✅ sysctl 收敛完成（override 已保证 last-wins）")


def force_apply_sysctl_runtime():
    echo("🧷 强制写入 sysctl runtime（防止云镜像/agent 覆盖）")
    run(["sysctl", "--system"], timeout=60)
    if has_sysctl_key("net.ipv4.conf.all.rp_filter"):
        set_sysctl("net.ipv4.conf.all.rp_filter", Cfg.RP_FILTER)
        set_sysctl("net.ipv4.conf.default.rp_filter", Cfg.RP_FILTER)
        for p in glob.glob("/proc/sys/net/ipv4/conf/*/rp_filter"):
            write_proc(p, Cfg.RP_FILTER)
        echo(f"  ✅ rp_filter 已逐接口强制覆盖为 {Cfg.RP_FILTER}")


# === 清理旧配置 ===
def clean_old_config():
    echo("🧹 清理旧配置...")
    need_clean = os.path.isfile("/etc/systemd/system/net-optimize.service") \
        or os.path.isdir(CONFIG_DIR)
    if not need_clean:
        for cmd in ("iptables", "iptables-legacy", "ip6tables", "ip6tables-legacy"):
            if have_cmd(cmd) and any(re.search(r"TCPMSS|DSCP", l)
                                     for l in ipt_rules(cmd)):
                need_clean = True
                break
    if not need_clean:
        echo("✅ 未发现旧配置，跳过清理")
        os.makedirs(CONFIG_DIR, exist_ok=True)
        return

    echo("🔎 发现旧配置，开始清理...")
    run(["systemctl", "stop", "net-optimize.service"], timeout=10)
    run(["systemctl", "disable", "net-optimize.service"], timeout=10)
    try:
        os.remove("/etc/systemd/system/net-optimize.service")
    except Exception:  # noqa
        pass

    # 清理所有后端的 TCPMSS + DSCP 规则（IPv4 + IPv6）——4.5.17 起 DSCP 不再打，正好清掉老版本残留
    ipt_clear(V4_CMDS + V6_CMDS, PAT_OWN_MANGLE)
    try:
        os.remove(MPTCP_SYSCTL_OLD)        # 4.5.17 起不再开 MPTCP，老版本写的持久化文件删掉
    except Exception:  # noqa
        pass

    os.makedirs(CONFIG_DIR, exist_ok=True)
    for f in (CONFIG_FILE, MODULES_FILE):
        try:
            os.remove(f)
        except Exception:  # noqa
            pass
    echo("✅ 旧配置清理完成")


def clean_legacy_bash():
    """老 bash 版留下的三个脚本（--check 一直提示「可删除」）：先看 systemd 单元、cron、网卡钩子里
       还有没有谁写着它们的路径，没人调用才删；有人调用的一个不动。"""
    refs = run(["crontab", "-l"], timeout=5).stdout
    for pat in LEGACY_REFS:
        for f in glob.glob(pat):
            if os.path.isfile(f):
                refs += read_text(f)
    gone = [f for f in LEGACY_BASH if os.path.exists(f) and f not in refs]
    for f in gone:
        _rm(f)
    if gone:
        echo(f"🧹 已删除老 bash 版遗留：{'、'.join(os.path.basename(f) for f in gone)}")


# === nginx 源自愈（Ubuntu/Debian 混源、noble 混淆检测）===
def nginx_sources_selfheal(distro):
    ts = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    for f in glob.glob("/etc/apt/sources.list.d/*nginx*.list") + \
            glob.glob("/etc/apt/sources.list.d/*nginx*.sources"):
        content = read_text(f)
        if distro == "ubuntu" and re.search(r"nginx\.org/packages(/mainline)?/debian", content):
            os.rename(f, f"{f}.disabled.{ts}")
            echo(f"🧹 [APT自愈] Ubuntu 检测到 nginx Debian 源，已禁用：{os.path.basename(f)}")
        elif distro == "debian" and re.search(r"nginx\.org/packages(/mainline)?/ubuntu", content):
            os.rename(f, f"{f}.disabled.{ts}")
            echo(f"🧹 [APT自愈] Debian 检测到 nginx Ubuntu 源，已禁用：{os.path.basename(f)}")
        elif re.search(r"nginx\.org/packages(/mainline)?/debian.*\bnoble\b", content):
            os.rename(f, f"{f}.disabled.{ts}")
            echo(f"🧹 [APT自愈] 检测到 debian 路径却使用 noble，已禁用：{os.path.basename(f)}")


# === 工具安装（可选，含 APT 源自愈）===
def maybe_install_tools():
    if Cfg.SKIP_APT:
        echo("⏭️ 跳过工具安装（SKIP_APT=1）")
        return
    if not have_cmd("apt-get"):
        echo("ℹ️ 非APT系统，跳过工具安装")
        return

    distro, _ = detect_distro()
    nginx_sources_selfheal(distro)

    echo("🧰 安装必要工具...")
    check_dpkg_clean()
    if apt(["update", "-y"]).returncode != 0:
        echo("⚠️ apt update 失败（已忽略，不影响主流程）")

    packages = ("ca-certificates curl wget gnupg2 lsb-release "
                "ethtool iproute2 irqbalance chrony "
                "nftables conntrack iptables iptables-persistent "
                "software-properties-common apt-transport-https").split()
    if apt(["install", "-y", "--no-install-recommends"] + packages).returncode != 0:
        echo("⚠️ 部分包安装失败（已忽略）")
    run(["systemctl", "enable", "--now", "irqbalance", "chrony"], timeout=30)


# === Ulimit 优化 ===
def setup_ulimit():
    echo("📂 优化文件描述符限制...")
    write_text("/etc/security/limits.d/99-net-optimize.conf",
               "# Net-Optimize Ultimate - File Descriptor Limits\n"
               "*    soft nofile 1048576\n"
               "*    hard nofile 1048576\n"
               "root soft nofile 1048576\n"
               "root hard nofile 1048576\n")

    sysconf = read_text("/etc/systemd/system.conf")
    if re.search(r"^DefaultLimitNOFILE=", sysconf, re.M):
        sysconf = re.sub(r"^DefaultLimitNOFILE=.*$",
                         "DefaultLimitNOFILE=1048576", sysconf, flags=re.M)
    else:
        sysconf += "\nDefaultLimitNOFILE=1048576\n"
    write_text("/etc/systemd/system.conf", sysconf)

    for pam_file in ("/etc/pam.d/common-session",
                     "/etc/pam.d/common-session-noninteractive"):
        if os.path.isfile(pam_file) and "pam_limits.so" not in read_text(pam_file):
            with open(pam_file, "a") as f:
                f.write("session required pam_limits.so\n")

    run(["systemctl", "daemon-reload"], timeout=30)
    echo("✅ ulimit 配置完成")


# === 拥塞控制与队列算法 ===
def setup_tcp_congestion():
    global FINAL_CC, FINAL_QDISC
    echo("📶 设置TCP拥塞算法和队列...")

    # 【队列一律优先 fq】仓库主人 10/25 同意：
    #   · 服务端出口网卡（1~10G 虚拟网卡）几乎不是瓶颈，排队发生在跨境段和用户那头，
    #     本机的 AQM（fq_pie / cake）基本触发不了；
    #   · BBR 靠按瓶颈速率均匀发包（pacing），fq 能把 pacing 交给队列层（EDT 时间戳）做，
    #     最平滑最省 CPU；fq_pie / cake / pfifo_fast 都不认，BBR 只能退回每连接一个定时器；
    #   · fq 按流公平，多人并发互不拖累；pfifo_fast 单条 FIFO，一个大下载能把别人的小包堵在后面。
    # 所以「抢带宽」也换成 fq：吞吐由 BBR 和路径瓶颈决定，本机换 pfifo_fast 并不会更快。
    # fq_pie 留作显式开关（ENABLE_FQ_PIE=1）；没有 fq 的老内核依次退 fq_pie / pie / pfifo_fast。
    order = ["fq_pie", "fq", "pie"] if Cfg.ENABLE_FQ_PIE else ["fq", "fq_pie", "pie"]
    if Cfg.AGGRESSIVE_MODE:
        order = ["fq", "pfifo_fast"]
    # 【fq 模块先装上】以前只设 default_qdisc=fq、靠内核临场自己加载 sch_fq：模块在就没事，不在就一声不吭
    # 退成 fq_pie / pie / 老默认，--check 还一直提示「再跑一次就换上」——跑多少次都一样。
    # 10/25 查过 Ubuntu 24.04 各家云内核（通用 / 谷歌 / AWS / Azure / 甲骨文）和 22.04 的通用 / 谷歌 / AWS：
    # sch_fq、tcp_bbr 都在基础模块包里；22.04 及以前的精简版 kvm 内核压根没编进 fq（BBR、cake 也没有），装什么都没用。
    fq_ok = ensure_kmod("sch_fq", "NET_SCH_FQ")
    FINAL_QDISC = next((q for q in order if try_set_qdisc(q)), "") \
        or get_sysctl("net.core.default_qdisc")
    if Cfg.AGGRESSIVE_MODE:
        echo(f"  ⚡ 激进模式：队列算法 {FINAL_QDISC}（激进参数 + 按流公平）")

    # 原厂内核（Debian / Ubuntu）的 bbr 是模块 tcp_bbr，没加载前 tcp_available_congestion_control
    # 里只有「reno cubic」。以前只看这张表：原厂内核上选成 cubic、写进 sysctl 文件，
    # 换上 XanMod（默认就是 bbr）重启后又被这个文件压回 cubic。所以先挨个 modprobe 再看表
    # （没有的模块报错无妨，编进内核的本来就在表里）。
    for cc in ("bbr3", "bbr2", "bbrplus", "bbr"):
        run(["modprobe", f"tcp_{cc}"], timeout=10)
    available = get_sysctl("net.ipv4.tcp_available_congestion_control").split()
    target_cc = "cubic"
    # 优先级：bbr3 > bbr2 > bbrplus > bbr > cubic
    for cc in ("bbr3", "bbr2", "bbrplus", "bbr"):
        if cc in available:
            target_cc = cc
            break
    if has_sysctl_key("net.ipv4.tcp_congestion_control"):
        set_sysctl("net.ipv4.tcp_congestion_control", target_cc)
    FINAL_CC = get_sysctl("net.ipv4.tcp_congestion_control")

    echo(f"✅ 最终生效拥塞算法: {cc_label(FINAL_CC)}")
    echo(f"✅ 最终生效队列算法: {FINAL_QDISC}")
    if target_cc.startswith("bbr") and FINAL_CC != target_cc:
        echo(f"⚠️ 提示: 尝试启用 {target_cc} 失败，系统自动回退到了 {FINAL_CC}")
    lack = [x for x, miss in (("fq", FINAL_QDISC != "fq" and not fq_ok and not Cfg.ENABLE_FQ_PIE),
                              ("BBR", not FINAL_CC.startswith("bbr") and kernel_has("TCP_CONG_BBR") == "n")) if miss]
    if lack:
        echo(f"⚠️ 这台内核（{_uname().release}）没有 {'、'.join(lack)}，只能用 {FINAL_QDISC} / {FINAL_CC}；要用得换内核")
    persist_net_modules()


# === 节点画像 → 保留端口（ip_local_reserved_ports）===
# 以前写死 15000-45000：跟 xy-installer 挑节点端口的区间碰巧一样才罩住（两边各写死），池子外的全漏了——
# CDN 节点 2053 / 8443、nginx 本地 8443-8445、自己指定的订阅端口、20000-60000 里挑的 hy2 跳跃段，
# 还有 OpenList 5244 / Emby 8096 / AdGuard 这些：重启那一下端口要是正被出站连接占着，就起不来。
# 现在 xy-installer 把节点占的端口写成「节点画像」，这边照单摘；节点一变它调 --apply-profile，
# 只刷这一个内核参数，不重跑整套、不重启任何服务。
# 【不漏】画像只有端口（没有 UUID / 密码 / 域名），放在 /etc/bgpeer（root-only）；写端口的 sysctl 文件也收成 0600。
# 本机进程照样能从 /proc/sys 读到保留了哪些端口——它们本来就能从 /proc/net/tcp、ps 看到节点在监听什么，
# 不多漏东西，也不出这台机器。
NETPROFILE = "/etc/bgpeer/netprofile.json"
EPHEMERAL = (1024, 65535)               # 写进 ip_local_port_range 的临时端口池
RESERVED_PROC = "/proc/sys/net/ipv4/ip_local_reserved_ports"
POOL_DEFAULT = "15000-45000"            # 没有画像时的老规矩（节点脚本挑端口的区间）
_RESERVED_SIG = ""                      # 这一趟按哪版画像算的，跑完记进 config 的 PROFILE_SIG


def _spec_parse(spec):
    """「443,15000-45000」→ [(443, 443), (15000, 45000)]；认不出的段跳过。"""
    out = []
    for part in str(spec or "").split(","):
        a, _, b = part.strip().partition("-")
        if a.isdigit() and (b == "" or b.isdigit()) and int(a) <= int(b or a) <= 65535:
            out.append((int(a), int(b or a)))
    return out


def _spec_join(ivs):
    """[(起, 止)…] → 合并重叠 / 相邻的段 →「443,15000-45000」（内核读回来也是这个写法）。"""
    merged = []
    for lo, hi in sorted(ivs):
        if merged and lo <= merged[-1][1] + 1:
            merged[-1][1] = max(merged[-1][1], hi)
        else:
            merged.append([lo, hi])
    return ",".join(str(lo) if lo == hi else f"{lo}-{hi}" for lo, hi in merged)


def _spec_covers(have, lo, hi):
    """have（内核读回来的合并段）里有一段整个罩住 lo-hi。"""
    return any(a <= lo and hi <= b for a, b in have)


def tcp_listen_ports():
    """本机正在监听的 TCP 端口（/proc/net/tcp、tcp6 里状态 0A）。只读本机文件。
       UDP 不收：sing-box 替用户发的 QUIC、DNS 这些客户端套接字在表里跟服务端口长得一样，
       收进来会把一堆随机端口锁死；节点自己的 UDP 端口画像里有。"""
    ports = set()
    for f in ("/proc/net/tcp", "/proc/net/tcp6"):
        for line in read_text(f).splitlines()[1:]:
            col = line.split()
            if len(col) > 3 and col[3] == "0A":
                try:
                    ports.add(int(col[1].rsplit(":", 1)[1], 16))
                except (IndexError, ValueError):
                    pass
    return ports


def read_netprofile():
    """节点画像 → (dict, 签名)；没有 / 读不了 / 不像画像返回 (None, "")。
       签名 = 文件 sha256 前 12 位：跑完记进 config 的 PROFILE_SIG，xy-installer 拿它对——对不上就叫这边刷新。"""
    try:
        with open(NETPROFILE, "rb") as f:
            raw = f.read()
        prof = json.loads(raw)
    except (OSError, ValueError):
        return None, ""
    if not isinstance(prof, dict):
        return None, ""
    return prof, hashlib.sha256(raw).hexdigest()[:12]


def reserved_plan():
    """要从临时端口池摘掉的端口 → (「2053,5244,15000-45000」, 个数说明, 画像签名)。
       有画像：节点脚本挑新端口的整段池子 + 池子外的节点端口 + hy2 跳跃段；
       没画像（没装节点脚本 / 还是老版）：老规矩整段 15000-45000。两种都再加本机正在监听的 TCP 端口。
       只收临时端口池里的（1024-65535），池外的本来不会被出站连接占。
       【整段池子为什么还留着】新协议从挑端口到真正绑上要几十秒（下内核、签证书）：只留在用的端口，
       这段空档里出站连接可能正好占走新端口，节点就起不来。"""
    lo, hi = EPHEMERAL
    prof, sig = read_netprofile()
    ivs, node, hops = [], set(), []
    if prof is not None:
        ivs += _spec_parse(prof.get("pool"))
        for k in ("tcp", "udp"):
            node |= {p for p in prof.get(k) or [] if isinstance(p, int) and lo <= p <= hi}
        for r in prof.get("ranges") or []:
            hops += _spec_parse(r)
    else:
        ivs += _spec_parse(POOL_DEFAULT)
    listen = tcp_listen_ports()
    if prof is not None:     # 画像那会儿在听、这会儿正好在重启的也算上
        listen |= {p for p in prof.get("listen") or [] if isinstance(p, int)}
    listen = {p for p in listen if lo <= p <= hi}
    ivs += hops + [(p, p) for p in node | listen]
    ivs = [(max(a, lo), min(b, hi)) for a, b in ivs if a <= hi and b >= lo]
    info = {"profile": prof is not None, "node": len(node), "ranges": len(hops),
            "listen": len(listen - node)}
    return _spec_join(ivs), info, sig


def reserved_spec():
    """这一趟写进 sysctl 的保留端口：显式给了 RESERVED_PORTS 就照它（空 = 不保留），否则按节点画像算。"""
    global _RESERVED_SIG
    if Cfg.RESERVED_PORTS is not None:
        return Cfg.RESERVED_PORTS.strip()
    spec, _info, _RESERVED_SIG = reserved_plan()
    return spec


def _remember_reserved():
    """记下保留端口按什么来的：手动指定的记 RESERVED_PORTS（之后 --apply-profile 不按画像改）；
       按画像的记 PROFILE_SIG（xy-installer 拿它对上号）。setup_mss_clamping 会整份重写 config，所以排在它后面。"""
    if Cfg.RESERVED_PORTS is not None:
        config_set("RESERVED_PORTS", Cfg.RESERVED_PORTS.strip())
    else:
        config_set("PROFILE_SIG", _RESERVED_SIG)


def _reserved_summary(info):
    return (f"节点端口 {info['node']} 个 · 跳跃段 {info['ranges']} 段 · "
            f"本机其它服务 {info['listen']} 个")


def cmd_apply_profile():
    """--apply-profile：节点变了（装 / 删协议、换订阅端口、CDN 增删）由 xy-installer 调。
       只按节点画像刷新保留端口：一个内核参数 + sysctl 文件里那一行。不重跑整套优化、不出网、
       不重启任何服务——保留端口只管以后自动分配的端口，连着的连接、在播的片都不受影响。"""
    if not os.path.isfile(SYSCTL_AUTH_FILE):
        echo("⚠️ 还没跑过网络优化，跳过")
        return
    cfg = config_read()
    if "RESERVED_PORTS" in cfg:
        echo("ℹ️ 保留端口是手动指定的（RESERVED_PORTS），不按节点画像改")
        return
    spec, info, sig = reserved_plan()
    conf = read_text(SYSCTL_AUTH_FILE)
    line = f"net.ipv4.ip_local_reserved_ports = {spec}"
    pat = re.compile(r"^[ \t]*net\.ipv4\.ip_local_reserved_ports[ \t]*=.*$", re.M)
    rng = re.compile(r"^[ \t]*net\.ipv4\.ip_local_port_range[ \t]*=.*$", re.M)
    if pat.search(conf):
        new = pat.sub(lambda _m: line, conf)
    elif rng.search(conf):
        new = rng.sub(lambda m: m.group(0) + "\n" + line, conf, count=1)
    else:
        new = conf.rstrip("\n") + "\n" + line + "\n"
    if new != conf:
        if read_text(SYSCTL_AUTH_FILE) != conf:     # 整套优化正好在跑、刚重写了这个文件：别拿旧内容盖回去
            echo("⚠️ 网络优化正在跑，这次先不刷（它跑完自己会按画像写）")
            return
        write_text(SYSCTL_AUTH_FILE, new, mode=SYSCTL_AUTH_MODE)
    else:
        os.chmod(SYSCTL_AUTH_FILE, SYSCTL_AUTH_MODE)   # 老版写的是 0644
    live = set_sysctl("net.ipv4.ip_local_reserved_ports", spec) or write_proc(RESERVED_PROC, spec)
    config_set("PROFILE_SIG", sig)               # 写不进内核也记：不然节点脚本每进一次面板都叫一遍
    if live:
        echo(f"✔ 保留端口已按节点画像刷新（{_reserved_summary(info)}）")
    else:
        echo("⚠️ 保留端口写不进内核（容器里没权限？），已记进 sysctl 文件")


def check_reserved(cfg):
    """--check 里保留端口那一行：跟节点对上没有。只报个数，不把端口印上屏（这屏常截图发给别人看）。"""
    if "RESERVED_PORTS" in cfg:
        echo("ℹ️ 保留端口：手动指定（RESERVED_PORTS）")
        return
    spec, info, _sig = reserved_plan()
    have = _spec_parse(read_text(RESERVED_PROC).strip())
    if any(not _spec_covers(have, a, b) for a, b in _spec_parse(spec)):
        yellow("⚠️ 保留端口：跟节点还没对上（进一次节点面板或再跑一次优化就补上）")
    elif info["profile"]:
        green(f"✅ 保留端口：已跟节点对上（{_reserved_summary(info)}）")
    else:
        echo(f"ℹ️ 保留端口：没有节点画像，按老规矩整段 {POOL_DEFAULT}（另加本机服务 {info['listen']} 个）")


# === Sysctl 深度整合 ===
def write_sysctl_conf():
    echo("📊 写入内核参数配置文件...")

    total_ram_kb = meminfo_kb("MemTotal") or 1048576
    if Cfg.RAM_ADAPTIVE_BUFFERS:
        if total_ram_kb >= 8000000:
            rmem_max = wmem_max = 268435456   # ≥8GB: 256MB
        elif total_ram_kb >= 4000000:
            rmem_max = wmem_max = 134217728   # ≥4GB: 128MB
        elif total_ram_kb >= 2000000:
            rmem_max = wmem_max = 67108864    # ≥2GB: 64MB
        else:
            rmem_max = wmem_max = 33554432    # <2GB: 32MB
    else:
        rmem_max = wmem_max = 67108864
    rmem_default = wmem_default = 262144

    # tcp_mem: min/pressure/max（单位：页，4KB/页），RAM 的 1/32、1/8、1/4 + 下限
    tcp_mem_min = max(total_ram_kb // 4 // 32, 8192)
    tcp_mem_pressure = max(total_ram_kb // 4 // 8, 32768)
    tcp_mem_max = max(total_ram_kb // 4 // 4, 65536)

    cc = FINAL_CC or get_sysctl("net.ipv4.tcp_congestion_control")
    qdisc = FINAL_QDISC or get_sysctl("net.core.default_qdisc")
    L = []
    a = L.append

    a("# =========================================================")
    a(f"# 🚀 Net-Optimize Ultimate v{VERSION} - Kernel Parameters")
    a(f"# Generated: {datetime.now(timezone.utc).strftime('%F %T UTC')}")
    a("# =========================================================")
    a("")
    a("# === 拥塞控制 / 队列 ===")
    a(f"net.core.default_qdisc = {qdisc}")
    a(f"net.ipv4.tcp_congestion_control = {cc}")
    a("")
    a("# === 基础网络设置 ===")
    a("net.core.netdev_max_backlog = 250000")
    a("net.core.somaxconn = 1000000")
    a("net.ipv4.tcp_max_syn_backlog = 819200")
    a("net.ipv4.tcp_syncookies = 1")
    a("")
    a("# === 网卡收包预算 ===")
    a("net.core.netdev_budget = 600")
    a("net.core.netdev_budget_usecs = 3000")
    a("")
    a("# === 连接生命周期 ===")
    a("net.ipv4.tcp_fin_timeout = 15")
    a("net.ipv4.tcp_keepalive_time = 600")
    a("net.ipv4.tcp_keepalive_intvl = 15")
    a("net.ipv4.tcp_keepalive_probes = 2")
    a("net.ipv4.tcp_max_tw_buckets = 32768")
    a(f"net.ipv4.ip_local_port_range = {EPHEMERAL[0]} {EPHEMERAL[1]}")
    reserved = reserved_spec()
    if reserved:
        # 节点 / 本机服务的监听口从临时端口池摘掉，出站临时端口就撞不上（按节点画像算，见 reserved_plan）
        a(f"net.ipv4.ip_local_reserved_ports = {reserved}")
    a("")
    a("# === TCP算法优化 ===")
    a(f"net.ipv4.tcp_mtu_probing = {Cfg.ENABLE_MTU_PROBE}")
    a("net.ipv4.tcp_window_scaling = 1")
    a("net.ipv4.tcp_sack = 1")
    a("net.ipv4.tcp_slow_start_after_idle = 0")
    a("net.ipv4.tcp_no_metrics_save = 0")
    a("net.ipv4.tcp_ecn = 1")
    a("net.ipv4.tcp_ecn_fallback = 1")
    a(f"net.ipv4.tcp_notsent_lowat = {Cfg.TCP_NOTSENT_LOWAT}")
    # TFO 只是内核允许，节点的监听套接字故意不开：reality 冒充别人家网站，别人不回 TFO、我们回了就露馅；
    # 国内运营商还常丢带数据的 SYN，开了反而偶发连不上
    a("net.ipv4.tcp_fastopen = 3")
    a("net.ipv4.tcp_timestamps = 1")
    a("net.ipv4.tcp_autocorking = 0")
    a("net.ipv4.tcp_orphan_retries = 1")
    a("net.ipv4.tcp_retries2 = 15")
    a("net.ipv4.tcp_synack_retries = 1")
    a("net.ipv4.tcp_early_retrans = 3")
    a("net.ipv4.tcp_thin_linear_timeouts = 1")  # 游戏/交互小包流：线性重传替代指数退避
    a("")
    a("# === 低延迟轮询（默认关闭：全局忙等在小核数 VPS 上纯烧 CPU）===")
    a("net.core.busy_poll = 0")    # 专用大核机器可自行改 50 启用忙等轮询
    a("net.core.busy_read = 0")
    a("")
    # 注：tcp_low_latency 在 4.14+ 已移除；tcp_fack / tcp_frto 在 BBR 下无实际作用
    a("# === 内存缓冲区优化（基于物理内存动态计算，default=256KB 让 TCP autotuning 自行扩展）===")
    a(f"# 当前系统内存: {total_ram_kb // 1024} MB → rmem/wmem_max = {rmem_max // 1024 // 1024} MB")
    a(f"net.core.rmem_max = {rmem_max}")
    a(f"net.core.wmem_max = {wmem_max}")
    a(f"net.core.rmem_default = {rmem_default}")
    a(f"net.core.wmem_default = {wmem_default}")
    a("net.core.optmem_max = 65536")
    a(f"net.ipv4.tcp_rmem = 4096 87380 {rmem_max}")
    a(f"net.ipv4.tcp_wmem = 4096 65536 {wmem_max}")
    a("net.ipv4.udp_rmem_min = 16384")
    a("net.ipv4.udp_wmem_min = 16384")
    a(f"net.ipv4.udp_mem = {tcp_mem_min} {tcp_mem_pressure} {tcp_mem_max}")
    a(f"net.ipv4.tcp_mem = {tcp_mem_min} {tcp_mem_pressure} {tcp_mem_max}")
    a("")
    if Cfg.AGGRESSIVE_MODE:
        a("# === 激进模式参数（抢带宽）===")
        a("net.core.netdev_max_backlog = 1000000")
        a("net.ipv4.tcp_retries2 = 15")
        a("net.ipv4.tcp_slow_start_after_idle = 0")
        a("net.ipv4.tcp_no_metrics_save = 1")
        a("net.ipv4.tcp_notsent_lowat = 131072")
        a("net.ipv4.tcp_max_syn_backlog = 2097152")
        a("net.ipv4.udp_rmem_min = 65536")
        a("net.ipv4.udp_wmem_min = 65536")
        a("net.ipv4.udp_mem = 131072 262144 524288")
        a("net.ipv4.tcp_orphan_retries = 3")
        a("")
    a("# === 路由/转发 ===")
    a("net.ipv4.ip_forward = 1")
    a("net.ipv4.conf.all.forwarding = 1")
    a("net.ipv4.conf.default.forwarding = 1")
    a("net.ipv4.conf.all.route_localnet = 1")
    a(f"net.ipv4.conf.all.rp_filter = {Cfg.RP_FILTER}")
    a(f"net.ipv4.conf.default.rp_filter = {Cfg.RP_FILTER}")
    a("")
    a("# === 安全加固 ===")
    a("net.ipv4.conf.all.accept_redirects = 0")
    a("net.ipv4.conf.default.accept_redirects = 0")
    a("net.ipv4.conf.all.secure_redirects = 0")
    a("net.ipv4.conf.default.secure_redirects = 0")
    a("net.ipv4.conf.all.send_redirects = 0")
    a("net.ipv4.conf.default.send_redirects = 0")
    a("net.ipv4.icmp_echo_ignore_broadcasts = 1")
    a("net.ipv4.icmp_ignore_bogus_error_responses = 1")
    a("net.ipv4.icmp_echo_ignore_all = 0")
    a("")
    a("# === IPv6优化 ===")
    a("net.ipv6.conf.all.disable_ipv6 = 0")
    a("net.ipv6.conf.default.disable_ipv6 = 0")
    a("net.ipv6.conf.all.forwarding = 1")
    a("net.ipv6.conf.default.forwarding = 1")
    a("net.ipv6.conf.all.accept_ra = 2")
    a("net.ipv6.conf.default.accept_ra = 2")
    a("net.ipv6.conf.all.use_tempaddr = 2")
    a("net.ipv6.conf.default.use_tempaddr = 2")
    a("net.ipv6.conf.all.accept_redirects = 0")
    a("net.ipv6.conf.default.accept_redirects = 0")
    a("")
    a("# === 邻居表调优 ===")
    a("net.ipv4.neigh.default.gc_thresh1 = 2048")
    a("net.ipv4.neigh.default.gc_thresh2 = 4096")
    a("net.ipv4.neigh.default.gc_thresh3 = 8192")
    a("net.ipv6.neigh.default.gc_thresh1 = 2048")
    a("net.ipv6.neigh.default.gc_thresh2 = 4096")
    a("net.ipv6.neigh.default.gc_thresh3 = 8192")
    a("net.ipv4.neigh.default.unres_qlen = 10000")
    a("")
    a("# === 内核/文件系统安全 ===")
    a("kernel.kptr_restrict = 1")
    a("kernel.yama.ptrace_scope = 1")
    a("kernel.sysrq = 176")
    a("vm.mmap_min_addr = 65536")
    a("vm.max_map_count = 1048576")
    a("vm.swappiness = 1")
    # overcommit 一律用内核默认的启发式 0，不再设 2（4.5.23，10/29 GCP e2-micro 1G 内存跑完「1 档」整台卡死）。
    # 2 是严格提交记账：所有进程申请的虚拟内存总和不得超过 CommitLimit(= swap + RAM*ratio%)。
    # sing-box / xray / AdGuard 跟 Docker 工具链一样全是 Go 写的，Go 运行时一启动就预留大片虚拟地址空间——
    # 预留不等于占用物理内存，可严格模式照样计入 commit。1G 机上节点几个 Go 进程一起就顶满了：
    # 物理内存明明还有，fork / exec 全报 [Errno 12] Cannot allocate memory，脚本里的 iptables、nginx -v、
    # 报告里的 sysctl 全变 N/A，连 reboot 都起不来；重启后临时 swap 没了，CommitLimit 更小，开机就卡死。
    # 以前只在检测到容器运行时退回 0，节点自己的 Go 进程没算进去。0 不会关掉 OOM killer，只是不做严格准入。
    a("vm.overcommit_memory = 0")
    a("kernel.pid_max = 4194304")
    a("")
    a("fs.protected_fifos = 1")
    a("fs.protected_hardlinks = 1")
    a("fs.protected_regular = 2")
    a("fs.protected_symlinks = 1")
    a("")
    # 【be_liberal】开机恢复会无条件加 conntrack INVALID→DROP；而跨境链路乱序 / 重传多，conntrack 的
    # TCP 窗口跟踪会把一部分合法的「窗口外」包判 INVALID 丢掉（规则插进去时中途接手的连接拿不到
    # 窗口缩放信息，更容易误判）→ 偶发卡顿、掉速。be_liberal=1 只把窗口外的 RST 当无效、其余放行，
    # 高带宽长链路的标准做法（Kubernetes kube-proxy 也这么设）。所以不跟 ENABLE_CONNTRACK_TUNE 走。
    a("# === conntrack：窗口外的包别误丢（配合 INVALID→DROP）===")
    a("net.netfilter.nf_conntrack_tcp_be_liberal = 1")
    a("")
    if Cfg.ENABLE_CONNTRACK_TUNE:
        a("# === 连接跟踪优化 ===")
        a(f"net.netfilter.nf_conntrack_max = {Cfg.NFCT_MAX}")
        a("net.netfilter.nf_conntrack_udp_timeout = 30")
        a("net.netfilter.nf_conntrack_udp_timeout_stream = 180")
        a("net.netfilter.nf_conntrack_tcp_timeout_established = 432000")
        a("net.netfilter.nf_conntrack_tcp_timeout_time_wait = 120")
        a("net.netfilter.nf_conntrack_tcp_timeout_close_wait = 60")
        a("net.netfilter.nf_conntrack_tcp_timeout_fin_wait = 120")
        a("")

    write_text(SYSCTL_AUTH_FILE, "\n".join(L) + "\n", mode=SYSCTL_AUTH_MODE)
    if run(["sysctl", "-e", "--system"], timeout=60).returncode != 0:
        echo("⚠️ 部分参数不支持，但不影响其他项")
    echo(f"✅ sysctl 参数已写入并应用：{SYSCTL_AUTH_FILE}")


# === 连接跟踪模块加载 + 触发 ===
CONNTRACK_MODULES = ["nf_conntrack", "nf_conntrack_netlink",
                     "nf_conntrack_ftp", "nf_nat", "xt_MASQUERADE"]


def conntrack_invalid_drop_rules():
    """INVALID -> DROP 触发规则（主流程与 --boot 共用）。"""
    if not have_cmd("iptables"):
        return False
    for chain in ("INPUT", "OUTPUT"):
        chk = run(["iptables", "-t", "filter", "-C", chain, "-m", "conntrack",
                   "--ctstate", "INVALID", "-j", "DROP"], timeout=5)
        if chk.returncode != 0:
            run(["iptables", "-t", "filter", "-I", chain, "1", "-m", "conntrack",
                 "--ctstate", "INVALID", "-j", "DROP"], timeout=5)
    return True


def setup_conntrack():
    if not Cfg.ENABLE_CONNTRACK_TUNE:
        echo("⏭️ 跳过连接跟踪调优")
        return
    echo("🔗 连接跟踪（conntrack）初始化...")

    for m in CONNTRACK_MODULES:
        run(["modprobe", m], timeout=10)

    write_text(CONNTRACK_MODULES_CONF,
               "# Net-Optimize: conntrack/nat modules\n" +
               "".join(f"{m}\n" for m in CONNTRACK_MODULES))
    echo(f"  ✅ 已写入开机模块加载: {CONNTRACK_MODULES_CONF}")
    # 老装机留下的通用名那份：只有确认是本模块写的才删，别人的同名文件不碰
    if "Net-Optimize" in read_text(CONNTRACK_MODULES_CONF_OLD):
        _rm(CONNTRACK_MODULES_CONF_OLD)
        echo(f"  🧹 已清理旧文件名：{CONNTRACK_MODULES_CONF_OLD}")
    write_text(MODULES_FILE, "".join(f"{m}\n" for m in sorted(set(CONNTRACK_MODULES))))
    run(["systemctl", "restart", "systemd-modules-load"], timeout=30)

    # conntrack 哈希桶扩容至 max/4（高并发中转降低查表碰撞）
    hashsize = Cfg.NFCT_MAX // 4
    if write_proc("/sys/module/nf_conntrack/parameters/hashsize", hashsize):
        echo(f"  ✅ conntrack hashsize={hashsize}（max/4，降低哈希碰撞）")
    write_text("/etc/modprobe.d/net-optimize-conntrack.conf",
               f"options nf_conntrack hashsize={hashsize}\n")

    if conntrack_invalid_drop_rules():
        echo("  ✅ 已写入 conntrack 触发规则（INVALID -> DROP）：INPUT/OUTPUT")

    cnt = read_text("/proc/sys/net/netfilter/nf_conntrack_count").strip()
    if cnt:
        echo(f"  🔎 nf_conntrack_count={cnt}")
    echo("✅ 连接跟踪配置完成")


# === 网卡 Offload 优化（GRO/GSO/TSO + UDP GRO 转发 + LRO off）===
def apply_offload_runtime(iface):
    """把 offload 真正打到网卡上。返回 (开成功几项, UDP GRO 转发是否开上)。

    【单独抽出来是为了让 --boot 也能调】原来开机恢复完全指望那条 udev 规则，而
    cmd_boot_apply 里压根没有 offload 这一步。现场两台机器一对比就露馅了：
    ens3 那台重启后 UDP GRO 是 on，eth0 那台是 off —— 同一份规则、同一个版本。

    最可能的原因是规则用了 NAME== 匹配：udev 里 NAME 只有在接口【被改过名】时
    才有值。ens3 是 systemd 预测命名改出来的（有值 → 命中），eth0 是内核直接给的
    （无值 → 不命中）。这条我在本地验证不了，所以不赌它 —— udev 规则照样写（还补上
    KERNEL== 那一路），但开机恢复不再只靠它。
    """
    n = 0
    for feature in ("gro", "gso", "tso", "sg", "rx", "tx"):
        if run(["ethtool", "-K", iface, feature, "on"], timeout=5).returncode == 0:
            n += 1
    run(["ethtool", "-K", iface, "tx-nocache-copy", "on"], timeout=5)
    # 关闭 LRO：本机开启了 ip_forward，LRO 合并后的包无法安全转发
    run(["ethtool", "-K", iface, "lro", "off"], timeout=5)
    # UDP GRO 转发 + 发送端分段：QUIC/Hysteria2/TUIC 降 CPU（内核 5.4+/6.x）
    ugro = run(["ethtool", "-K", iface, "rx-udp-gro-forwarding", "on"],
               timeout=5).returncode == 0
    run(["ethtool", "-K", iface, "tx-udp-segmentation", "on"], timeout=5)
    return n, ugro


def setup_nic_offload():
    if not Cfg.ENABLE_NIC_OFFLOAD:
        echo("⏭️ 跳过网卡 offload 优化")
        return
    echo("🔧 网卡 offload 优化...")
    if not have_cmd("ethtool"):
        echo("  ⚠️ ethtool 未安装，跳过")
        return
    iface = detect_outbound_iface()
    if not iface:
        echo("  ⚠️ 无法检测出口网卡，跳过")
        return

    # 直接逐项尝试开启并统计成功数（v3.8.0 用 grep 短名匹配 ethtool -k 长名
    # 输出永远不命中，实际从未触发开启；此处修正为直接尝试，行为只增不减）
    applied, ugro = apply_offload_runtime(iface)
    if ugro:
        echo("  ✅ UDP GRO 转发已开启（QUIC/UDP 代理加速）")
    else:
        echo("  ℹ️ UDP GRO 转发：网卡不支持或内核版本不足，已跳过")

    # 激进模式：加大发送队列 + ring buffer
    if Cfg.AGGRESSIVE_MODE:
        run(["ip", "link", "set", iface, "txqueuelen", "10000"], timeout=5)
        m = re.search(r"qlen (\d+)", run(["ip", "link", "show", iface], timeout=5).stdout)
        actual = int(m.group(1)) if m else 0
        if actual >= 10000:
            echo(f"  ⚡ 激进模式: txqueuelen={actual}")
        else:
            echo(f"  ⚠️ 激进模式: txqueuelen 设置未生效（当前 {actual or 'unknown'}，可能网卡不支持）")

        gout = run(["ethtool", "-g", iface], timeout=5).stdout
        pre = re.search(r"Pre-set maximums:.*?RX:\s*(\d+).*?TX:\s*(\d+)", gout, re.S)
        if pre:
            rx_max, tx_max = pre.group(1), pre.group(2)
            if int(rx_max) > 0:
                run(["ethtool", "-G", iface, "rx", rx_max], timeout=5)
            if int(tx_max) > 0:
                run(["ethtool", "-G", iface, "tx", tx_max], timeout=5)
        echo("  ⚡ 激进模式: ring buffer 已最大化")

    echo(f"  ✅ 出口网卡: {iface}，offload 已检查（成功开启 {applied} 项）")

    # 持久化：udev 规则开机自动应用
    # 【NAME 和 KERNEL 都写一条】udev 里 NAME 只有在接口被改过名时才有值：ens3 这种
    # systemd 预测命名的有值，eth0 这种内核直接给的没有 —— 只写 NAME== 的话后者永远
    # 不命中，重启后 offload 就没了。两条都命中也无妨，ethtool 这几下是幂等的。
    udev = ["# Net-Optimize: NIC offload 持久化"]
    for key in ("NAME", "KERNEL"):
        udev += [
            f'ACTION=="add", SUBSYSTEM=="net", {key}=="{iface}", '
            f'RUN+="/usr/sbin/ethtool -K {iface} gro on gso on tso on sg on '
            f'tx-nocache-copy on lro off"',
            f'ACTION=="add", SUBSYSTEM=="net", {key}=="{iface}", '
            f"RUN+=\"/bin/sh -c '/usr/sbin/ethtool -K {iface} "
            f"rx-udp-gro-forwarding on tx-udp-segmentation on 2>/dev/null || true'\"",
        ]
        if Cfg.AGGRESSIVE_MODE:
            udev.append(f'ACTION=="add", SUBSYSTEM=="net", {key}=="{iface}", '
                        f'RUN+="/usr/sbin/ip link set {iface} txqueuelen 10000"')
    write_text("/etc/udev/rules.d/99-net-optimize-offload.rules", "\n".join(udev) + "\n")
    echo("  ✅ offload 持久化：/etc/udev/rules.d/99-net-optimize-offload.rules")

    # 自适应中断合并（降低延迟，平衡吞吐）
    if Cfg.ENABLE_IRQ_COALESCING:
        if run(["ethtool", "-C", iface, "adaptive-rx", "on", "adaptive-tx", "on"],
               timeout=5).returncode == 0:
            echo("  ✅ 中断合并：自适应模式已开启（adaptive-rx/tx on）")
        elif run(["ethtool", "-C", iface, "rx-usecs", "50", "tx-usecs", "50"],
                 timeout=5).returncode == 0:
            echo("  ✅ 中断合并：固定 50μs (rx/tx-usecs)")
        else:
            echo("  ℹ️ 中断合并：网卡不支持，已跳过")

    # WireGuard 接口 UDP GRO 转发（降低 WG 中转 CPU 占用）
    if Cfg.ENABLE_WG_OPT:
        r = run(["ip", "-o", "link", "show", "type", "wireguard"], timeout=5)
        wg_ifaces = [l.split(": ")[1].split("@")[0] for l in r.stdout.splitlines()
                     if ": " in l]
        if wg_ifaces:
            for wg in wg_ifaces:
                run(["ethtool", "-K", wg, "rx-udp-gro-forwarding", "on"], timeout=5)
            echo("  ✅ WireGuard 接口 UDP GRO 转发已开启")
        else:
            echo("  ℹ️ 未检测到 WireGuard 接口，跳过 WG 接口 GRO")


# === RPS/RFS 多核收包均衡 + XPS 发送端分发 ===
def setup_rps_rfs():
    if not Cfg.ENABLE_RPS_RFS:
        echo("⏭️ 跳过 RPS/RFS 配置")
        return
    echo("🔧 RPS/RFS 多核收包均衡...")
    iface = detect_outbound_iface()
    if not iface:
        echo("  ⚠️ 无法检测出口网卡，跳过")
        return
    ncpu = os.cpu_count() or 1
    if ncpu <= 1:
        echo("  ℹ️ 单核 CPU，RPS/RFS 无需配置")
        return

    cpu_mask = format((1 << ncpu) - 1, "x")
    rps_applied = 0
    for q in glob.glob(f"/sys/class/net/{iface}/queues/rx-*/rps_cpus"):
        if write_proc(q, cpu_mask):
            rps_applied += 1

    rfs_entries = 32768 * ncpu
    write_proc("/proc/sys/net/core/rps_sock_flow_entries", rfs_entries)
    rfs_per_queue = rfs_entries // (rps_applied if rps_applied > 0 else 1)
    for q in glob.glob(f"/sys/class/net/{iface}/queues/rx-*/rps_flow_cnt"):
        write_proc(q, rfs_per_queue)

    echo(f"  ✅ {iface}: RPS 掩码={cpu_mask} ({ncpu}核), "
         f"RFS entries={rfs_entries}, queues={rps_applied}")

    # 持久化：systemd-tmpfiles
    lines = ["# Net-Optimize: RPS/RFS 持久化",
             f"w /proc/sys/net/core/rps_sock_flow_entries - - - - {rfs_entries}"]
    for q in glob.glob(f"/sys/class/net/{iface}/queues/rx-*/rps_cpus"):
        lines.append(f"w {q} - - - - {cpu_mask}")
    for q in glob.glob(f"/sys/class/net/{iface}/queues/rx-*/rps_flow_cnt"):
        lines.append(f"w {q} - - - - {rfs_per_queue}")

    # XPS：发包绑核，与 RPS 配合减少跨核锁竞争
    if Cfg.ENABLE_XPS:
        xps_applied = 0
        for q in glob.glob(f"/sys/class/net/{iface}/queues/tx-*/xps_cpus"):
            if write_proc(q, cpu_mask):
                xps_applied += 1
                lines.append(f"w {q} - - - - {cpu_mask}")
        if xps_applied > 0:
            echo(f"  ✅ XPS 已配置：{xps_applied} 个 TX 队列绑定掩码={cpu_mask}")
        else:
            echo("  ℹ️ XPS：未发现可配置的 TX 队列（单队列网卡或不支持）")

    write_text("/etc/tmpfiles.d/net-optimize-rps.conf", "\n".join(lines) + "\n")
    echo("  ✅ RPS/RFS 持久化：/etc/tmpfiles.d/net-optimize-rps.conf")


# === DSCP 打标：4.5.17 起去掉（仓库主人 10/25 同意）===
# 原来 EF 按 `udp --dport 443` 打，标的是「节点替用户去外网的 QUIC」；AF41 只覆盖 ≤200B、目的端口
# 非 443 的 UDP 小包；占大头的 TCP 协议（reality/vless/vmess/trojan）发给用户的包一个都没标。
# 公网又会把 DSCP 清零，它只对本机 cake/prio 有用，而服务端队列基本不堆——换成 fq 后也没有认
# DSCP 的队列了。老版本留下的规则：整套运行第一步 clean_old_config、开机恢复的 mangle flush、
# 守护进程启动时都会清掉（clear_dscp_residue）。
def clear_dscp_residue():
    """清掉老版本打的 DSCP EF / AF41 规则（所有后端、v4+v6）。幂等，没有就什么都不做。"""
    cmds = [c for c in V4_CMDS + V6_CMDS if c]
    ipt_clear(cmds, PAT_EF)
    ipt_clear(cmds, PAT_AF41)


# === CPU 调频策略优化 ===
def setup_cpu_governor():
    if not Cfg.ENABLE_CPU_GOVERNOR:
        echo("⏭️ 跳过 CPU 调频优化")
        return
    echo("⚡ CPU 调频策略优化（performance 模式）...")

    gov_files = glob.glob("/sys/devices/system/cpu/cpu*/cpufreq/scaling_governor")
    if not gov_files:
        echo("  ℹ️ 未发现 cpufreq 接口（容器/虚拟化环境不支持，已跳过）")
        return
    changed = 0
    for g in gov_files:
        if read_text(g).strip() != "performance" and write_proc(g, "performance"):
            changed += 1
    if changed > 0:
        echo(f"  ✅ {changed}/{len(gov_files)} 个 CPU 核心已切换到 performance 模式")
    else:
        echo(f"  ✅ CPU 调频已是 performance 模式（{len(gov_files)} 核心，无需变更）")

    if have_cmd("cpupower"):
        run(["cpupower", "frequency-set", "-g", "performance"], timeout=10)
    lines = ["# Net-Optimize: CPU performance governor"]
    lines += [f"w {g} - - - - performance" for g in gov_files]
    write_text("/etc/tmpfiles.d/net-optimize-cpufreq.conf", "\n".join(lines) + "\n")
    echo("  ✅ CPU 调频持久化：/etc/tmpfiles.d/net-optimize-cpufreq.conf")


# === MPTCP：4.5.17 起去掉（仓库主人 10/25 同意）===
# 只在内核里打开开关没用——sing-box / xray 不建 MPTCP 套接字、手机端也基本不走，纯空转（谷歌机上
# 还报「启用失败」）。老版本写的持久化文件由 clean_old_config / --reset 删掉；net.mptcp.enabled
# 本身回到内核默认，不去碰它。
MPTCP_SYSCTL_OLD = "/etc/sysctl.d/98-net-optimize-mptcp.conf"


# === 自动检测线路质量 + initcwnd 调整 ===
def ping_avg_rtt(target):
    """到 target 的平均 RTT（毫秒）。量不到返回 0.0。

    【-W 不是所有 ping 都有】和 -M 一样：iputils 有，inetutils / busybox 不一定。
    带 -W 被拒的话整条命令失败、一个 RTT 都量不到，而调用方会把这个 0 当成
    「RTT 真的很低」。所以退一步用不带 -W 的形式再试一次 —— timeout= 那层
    本来就兜着，不会卡住。"""
    for extra in (["-W", "2"], []):
        r = run(["ping", "-c", "3"] + extra + [target], timeout=20)
        m = re.search(r"=\s*[\d.]+/([\d.]+)/", r.stdout)
        if m:
            return float(m.group(1))
    return 0.0


def apply_initcwnd_routes(cwnd):
    """v4/v6 默认路由写 initcwnd/initrwnd（主流程、--boot、钩子共用）。"""
    r = run(["ip", "-4", "route", "show", "default"], timeout=5)
    gw = r.stdout.splitlines()[0] if r.stdout.strip() else ""
    if gw:
        parts = shlex.split(strip_route_params(gw))
        run(["ip", "route", "change"] + parts +
            ["initcwnd", str(cwnd), "initrwnd", str(cwnd)], timeout=5)
    r6 = run(["ip", "-6", "route", "show", "default"], timeout=5)
    gw6 = r6.stdout.splitlines()[0] if r6.stdout.strip() else ""
    if gw6:
        parts6 = shlex.split(strip_route_params(gw6))
        run(["ip", "-6", "route", "change"] + parts6 +
            ["initcwnd", str(cwnd), "initrwnd", str(cwnd)], timeout=5)
    return bool(gw), bool(gw6)


def setup_initcwnd():
    if not Cfg.ENABLE_INITCWND:
        echo("⏭️ 跳过 initcwnd 自动调整")
        return
    echo("📡 检测线路质量，自动调整 initcwnd...")

    rtts = [r for r in (ping_avg_rtt(t) for t in ("1.1.1.1", "8.8.8.8", "9.9.9.9"))
            if r > 0]
    # 【显示留一位小数】LA 这类机房到 1.1.1.1 不到 1ms，int() 截完就是 0，
    # 屏上打「平均 RTT: 0ms」跟"一个都没量到"长得一模一样，看的人分不出来。
    # 分档还是用整数，只是别让显示骗人。
    avg_f = (sum(rtts) / len(rtts)) if rtts else 0.0
    avg_rtt = int(avg_f)

    # 普通模式: <50ms→20 / 50-150ms→30 / >150ms→50；激进模式一律 64
    if Cfg.AGGRESSIVE_MODE:
        initcwnd = 64
        echo("  ⚡ 激进模式: initcwnd=64（最大初始窗口）")
    elif not rtts:
        # 【量不到 ≠ RTT 很低】原来两种都归成 avg_rtt=0，于是屏上打「平均 RTT: 0ms」
        # 看着像量出来的，而实际是三个目标一个都没通（ICMP 被挡、或这台机的 ping
        # 不认 -W）—— 而 0 恰好落进「<50ms」那一档，静默取了最保守的 20。
        # 说实话，并且取中间档：不知道线路好坏时，30 比 20 更不容易吃亏。
        initcwnd = 30
        echo("  ⚠️ 三个目标的 RTT 一个都没量到（ICMP 被挡，或这台机的 ping 不认 -W）")
        echo(f"  ℹ️ 按中间档取 initcwnd={initcwnd}（不是测出来的，只是默认值）")
    elif avg_rtt > 150:
        initcwnd = 50
    elif avg_rtt > 50:
        initcwnd = 30
    else:
        initcwnd = 20
    if rtts:
        echo(f"  ℹ️ 平均 RTT: {avg_f:.1f}ms（{len(rtts)}/3 个目标通）→ initcwnd={initcwnd}")

    got4, got6 = apply_initcwnd_routes(initcwnd)
    if got4:
        echo(f"  ✅ IPv4 默认路由 initcwnd={initcwnd} initrwnd={initcwnd}")
    if got6:
        echo(f"  ✅ IPv6 默认路由 initcwnd={initcwnd} initrwnd={initcwnd}")

    config_set("INITCWND", initcwnd, only_if_exists=True)
    echo("  ✅ initcwnd 配置完成")


# === 路径 MTU 探测（DF 置位 ping 从大到小试探）===
def _ping_with_df():
    """返回一个支持 -M do（设 DF 位、不许分片）的 ping 路径；没有返回 ""。

    【不能只试 PATH 里那一个】-M 只有 iputils 版的 ping 有；Debian 的
    inetutils-ping 和 busybox 的都没有，而两种实现可以同时装着（iputils 在
    /bin/ping、inetutils 在 /usr/bin/ping），谁排在 PATH 前面纯看运气。

    【这条踩过】现场一台 Debian：PATH 里是 inetutils 版，每次 `ping -M do`
    都返回"invalid option -- 'M'"，于是 probe_path_mtu 一路失败返回 0，
    MSS 回落到默认 1452（等于认定路径 MTU 是 1492 的 PPPoE），而那台机的
    路径 MTU 其实是满的 1500、该用 1460 —— 每个包白扔 8 字节，而且屏上报的
    原因是"ICMP 不通"，跟真实原因完全无关，照着查根本查不出来。
    """
    for c in ("ping", "/bin/ping", "/usr/bin/ping", "/usr/sbin/ping"):
        if not have_cmd(c) and not os.path.exists(c):
            continue
        if run([c, "-M", "do", "-s", "64", "-c1", "-W2", "127.0.0.1"],
               timeout=6).returncode == 0:
            return c
    return ""


def _tracepath_mtu(targets=("1.1.1.1", "8.8.8.8")):
    """没有能用的 ping 时的兜底：tracepath 自己会打出 pmtu。返回 0 表示没问到。

    【必须限跳数】tracepath 默认走满 30 跳，路上只要有几跳不回包就一路干等，
    很容易超过超时。而 run() 在超时那一刻会把【已经拿到的输出整个丢掉】，返回
    空串 —— 于是这里什么也匹配不到，静默返回 0，调用方就回落到默认 MSS。
    现场撞到的就是这个：机器上装着 tracepath、手动跑也确实能打出 pmtu 1500，
    但从这里调就永远是 0。

    【为什么限 12 跳够用】pmtu 是由路上最窄的那一跳宣告的，而收窄通常发生在
    靠近本端的接入段（隧道、PPPoE）。走满 30 跳只是为了看清远端拓扑，对量 MTU
    没有额外收益，却把耗时拉长一个量级。

    【超时就当没量到，不拿半截输出凑数】半截输出里最后一个 pmtu 可能只是本机
    网卡那条（第一行就是），后面更窄的跳还没走到。拿它去做 MSS clamp 是【往大了
    报】—— 而 MSS 报大了会直接造成黑洞，比报小了坏得多。所以宁可返回 0 走默认值。
    """
    if not have_cmd("tracepath"):
        return 0
    best = 0
    for t in targets:
        # 老版本的 tracepath 不认 -m 就退回不带参数的写法
        for args in (["-n", "-m", "12", t], ["-n", t]):
            r = run(["tracepath"] + args, timeout=60)
            if r.returncode == 124:          # 超时：见上面「不拿半截凑数」
                continue
            m = re.findall(r"pmtu (\d+)", (r.stdout or "") + (r.stderr or ""))
            if m:
                v = int(m[-1])
                best = v if not best else min(best, v)
                break
    return best


def probe_path_mtu(ping_cmd=None):
    # 载荷见 MSS_PROBE_SIZES：从 MTU 1500 一路探到 1280（IPv6 最小 MTU）
    p = ping_cmd if ping_cmd is not None else _ping_with_df()
    if not p:
        # 【别把"ping 不支持 -M"说成"ICMP 不通"】见 _ping_with_df 的注释：
        # 两者的处方完全不同，报错报歪了会把人带去查防火墙。
        return _tracepath_mtu()
    for size in MSS_PROBE_SIZES:
        for target in ("1.1.1.1", "8.8.8.8"):
            r = run([p, "-c1", "-W2", "-M", "do", "-s", str(size), target],
                    timeout=10)
            if r.returncode == 0:
                return size + 28
    return 0


# === MSS Clamping（IPv4 + IPv6，自动探测 + 后端检测 + 去重）===
def apply_one_tcpmss(cmd, iface, mss):
    return ipt_add(cmd, ["-p", "tcp", "--tcp-flags", "SYN,RST", "SYN",
                         "-j", "TCPMSS", "--set-mss", str(mss)], iface)


def strip_persistent_mangle():
    """从 netfilter-persistent 保存文件里只剥掉本脚本自己写过的 mangle 规则
       （TCPMSS clamp、老版本 DSCP 打标），别的软件的 mangle 规则一律不动。
       以前是整段删 *mangle：别的软件（比如容器 / VPN 的 MARK 规则）写进同一个文件
       的规则，开机就被清掉。*mangle 里没有别的规则剩下时才把空段整个拿掉。"""
    for pf in ("/etc/iptables/rules.v4", "/etc/iptables/rules.v6"):
        content = read_text(pf)
        if not content:
            continue
        m = re.search(r"^\*mangle\n.*?^COMMIT\n", content, flags=re.M | re.S)
        if not m:
            continue
        block = m.group(0)
        kept = [l for l in block.splitlines(keepends=True)
                if not (l.startswith("-A ") and re.search(PAT_OWN_MANGLE, l))]
        body = [l for l in kept if l.startswith("-A ")]
        new_block = "".join(kept) if body else ""
        new = content[:m.start()] + new_block + content[m.end():]
        if new != content:
            write_text(pf, new)
            yield pf


def setup_mss_clamping():
    if not Cfg.ENABLE_MSS_CLAMP:
        echo("⏭️ 跳过MSS Clamping")
        return

    for pf in strip_persistent_mangle():
        echo(f"  ℹ️ 已从 {pf} 中移除 mangle 段")
    # 确保 netfilter-persistent 启用（负责恢复 nat 表端口跳跃规则）
    run(["systemctl", "enable", "netfilter-persistent"], timeout=10)

    # MSS 自动探测：按实际路径 MTU 推导（MTU-40）；显式指定保持原值，探测失败用保守兜底
    mss = Cfg.MSS_VALUE
    if Cfg.MSS_AUTO and not Cfg.MSS_USER_SET and not have_cmd("ping"):
        # 没有 ping 可用：同样探不到，保守兜底（见 MSS_FALLBACK 的注释）
        mss = MSS_FALLBACK
        echo(f"ℹ️ 没有 ping 可用，路径 MTU 未知，使用保守兜底 MSS={mss}")
    elif Cfg.MSS_AUTO and not Cfg.MSS_USER_SET:
        _p = _ping_with_df()
        mtu = probe_path_mtu(_p)
        if mtu:
            mss = mtu - 40
            echo(f"✅ 路径 MTU 探测: {mtu} → MSS={mss}")
        else:
            # 探不到就往小了报（见 MSS_FALLBACK 的注释），不再用默认 1452
            mss = MSS_FALLBACK
            if not _p:
                # 【这几种原因要分开说】"ping 不支持 -M"、"有 tracepath 但也没量出来"、
                # "ICMP 被挡" 的处方完全不同，混成一句会把人带偏。
                # 【现场踩过】机器上装着 tracepath，却照样打"也没有 tracepath 兜底" ——
                # 照着这句去装 tracepath，装了也没用，因为它本来就在。
                echo(f"ℹ️ 这台机的 ping 用不了 -M do（多半是 inetutils/busybox 版），"
                     f"使用保守兜底 MSS={mss}")
                if have_cmd("tracepath"):
                    echo("   tracepath 在，但也没量出 pmtu。手动跑一下看它说什么：")
                    echo("     tracepath -n -m 12 1.1.1.1")
                else:
                    echo("   也没有 tracepath 兜底。二选一：")
                    echo("     apt install -y iputils-ping        # 装完重跑本模块")
                    echo("     apt install -y iputils-tracepath   # 或者用 tracepath")
            else:
                echo(f"ℹ️ 路径 MTU 探测失败（ICMP 不通），使用保守兜底 MSS={mss}")
    Cfg.MSS_VALUE = mss

    echo(f"📡 设置MSS Clamping (MSS={mss})...")
    iface = detect_outbound_iface()
    if iface:
        echo(f"✅ 检测到出口接口: {iface}")
    else:
        echo("⚠️ 无法确定出口接口，将使用全局规则")

    # 模块加载必须在后端检测前执行
    for m in ("ip_tables", "iptable_mangle", "ip6_tables", "ip6table_mangle"):
        run(["modprobe", m], timeout=10)

    ipt = detect_ipt_backend()
    if not ipt:
        echo("⚠️ iptables 不可用，跳过")
        return
    echo(f"  ℹ️ iptables 后端: {ipt}")

    write_text(CONFIG_FILE,
               f"ENABLE_MSS_CLAMP=1\nCLAMP_IFACE={iface}\nMSS_VALUE={mss}\n"
               f"RP_FILTER={Cfg.RP_FILTER}\nIPT_BACKEND={ipt}\n")

    # 1) 所有后端强制清理 → 2) 检测后端写 1 条 → 3) 去重验证
    ipt_clear(V4_CMDS, PAT_TCPMSS)
    if apply_one_tcpmss(ipt, iface, mss):
        echo(f"✅ MSS 规则已写入（{ipt}）")
    else:
        echo(f"❌ MSS 写入失败（{ipt}）")
        return
    ipt_dedup(ipt, PAT_TCPMSS)

    cnt = ipt_count(ipt, PAT_TCPMSS)
    if cnt == 1:
        echo("✅ TCPMSS 规则数量：1（正常）")
    elif cnt == 0:
        echo("⚠️ TCPMSS 规则数量：0（写入可能失败）")
    else:
        echo(f"⚠️ TCPMSS 规则数量：{cnt}（仍有重复，可能有其他服务在加）")
    echo("✅ MSS Clamping 设置完成")

    # IPv6 MSS Clamping（IPv6 头比 IPv4 大 20 字节）
    if Cfg.ENABLE_IPV6_MSS:
        echo("📡 设置 IPv6 MSS Clamping...")
        ip6 = ip6_cmd_for(ipt)
        if ip6:
            ipt_clear([ip6], PAT_TCPMSS, max_rounds=40)
            ipv6_mss = mss - 20
            apply_one_tcpmss(ip6, iface, ipv6_mss)
            ipt_dedup(ip6, PAT_TCPMSS)
            echo(f"  ✅ IPv6 MSS={ipv6_mss} ({ip6}), 规则数：{ipt_count(ip6, PAT_TCPMSS)}")
        else:
            echo("  ℹ️ ip6tables 不可用，跳过 IPv6 MSS")

    # 最终完整性校验：确认 IPv4 TCPMSS 仍然存在
    if ipt_count(ipt, PAT_TCPMSS) == 0:
        echo("  ⚠️ IPv4 TCPMSS 在 IPv6 处理后消失，重新写入...")
        apply_one_tcpmss(ipt, iface, mss)
        if ipt_count(ipt, PAT_TCPMSS) >= 1:
            echo("  ✅ IPv4 TCPMSS 已恢复")
        else:
            echo("  ❌ IPv4 TCPMSS 恢复失败")


# === 激进模式：网卡 tc qdisc 覆盖 ===
def setup_aggressive_tc():
    if Cfg.ADAPTIVE_QOS or not Cfg.AGGRESSIVE_MODE:
        return
    echo("⚡ 激进模式：覆盖网卡 tc qdisc...")
    if not have_cmd("tc"):
        echo("  ⚠️ tc 命令不可用，跳过")
        return
    iface = detect_outbound_iface()
    if not iface:
        echo("  ⚠️ 无法检测出口网卡，跳过")
        return
    reset_root_qdisc(iface)        # 交还内核默认 = setup_tcp_congestion 设好的 default_qdisc（fq）
    out = run(["tc", "qdisc", "show", "dev", iface, "root"], timeout=5).stdout.split()
    echo(f"  ✅ {iface} qdisc 已设置为: {out[1] if len(out) > 1 else 'unknown'}")
    echo("  ⚡ 无流量整形、不跑 AQM；fq 按 BBR 的节奏发包、按流公平")
    if Cfg.ADAPTIVE_QOS_MODE == "fixed_burst":
        config_set("ADAPTIVE_QOS_MODE", "fixed_burst", only_if_exists=True)
        config_set("AGGRESSIVE_MODE", 1, only_if_exists=True)
        echo("  ⚡ 纯暴力发包模式：固定 fq + 激进参数抢带宽（不切 cake）")


# === 游戏 QoS：cake / prio 双方案（tc 部分，--boot 与守护共用）===
CAKE_ARGS = ["cake", "diffserv4", "nat", "nowash", "no-split-gso"]
PRIO_MAP = "1 2 2 2 1 2 0 0 1 1 1 1 1 1 1 1".split()


def reset_root_qdisc(iface):
    """把网卡根队列交还内核默认（default_qdisc 已设成 fq：多队列网卡是 mq + 每队列 fq，单队列就是 fq）。
       【先显式挂一个再删】根队列是内核自动挂的默认（比如 mq + 旧默认 fq_pie 子队列）时，直接 del
       会报错、旧子队列也不会换；先 replace 成一个显式的再 del，内核才按新的 default_qdisc 重建。
       换的那一下可能丢几个包，跟守护进程切模式一样。"""
    run(["tc", "qdisc", "replace", "dev", iface, "root", "pfifo_fast"], timeout=5)
    run(["tc", "qdisc", "del", "dev", iface, "root"], timeout=5)


def tc_apply_cake(iface):
    return run(["tc", "qdisc", "replace", "dev", iface, "root"] + CAKE_ARGS,
               timeout=5).returncode == 0


def tc_apply_prio(iface):
    if run(["tc", "qdisc", "replace", "dev", iface, "root", "handle", "1:",
            "prio", "bands", "3", "priomap"] + PRIO_MAP, timeout=5).returncode != 0:
        return False
    for parent, handle in (("1:1", "10:"), ("1:2", "20:"), ("1:3", "30:")):
        run(["tc", "qdisc", "replace", "dev", iface, "parent", parent,
             "handle", handle, "fq_codel"], timeout=5)
    run(["tc", "filter", "del", "dev", iface, "parent", "1:"], timeout=5)
    # 小 UDP 包(≤128B) → band0（4.5.17 起不再打 DSCP，按 TOS 分档的两条过滤去掉了）
    run("tc filter add dev {i} parent 1: protocol ip prio 3 u32 "
        "match ip protocol 17 0xff match u16 0x0000 0xff80 at 2 flowid 1:1"
        .format(i=iface), timeout=5)
    return True


def ensure_cake_module():
    """加载 sch_cake，不可用时尝试装 linux-modules-extra（尊重 SKIP_APT；跟 fq 走同一个 ensure_kmod）。"""
    if ensure_kmod("sch_cake", "NET_SCH_CAKE"):
        return True
    echo("  ℹ️ sch_cake 用不了（将使用方案 B）")
    return False


def setup_game_qos():
    # 只有「3 固定 cake」档才固定挂 cake/prio。4.5.17 起自适应守护默认关——1/2 档守护关着时出口用 fq
    # （见 setup_adaptive_qos），这里要是照旧挂 cake 就把 fq 顶掉了。
    if Cfg.ADAPTIVE_QOS or Cfg.ADAPTIVE_QOS_MODE != "fixed_cake":
        return
    if not Cfg.ENABLE_GAME_QOS:
        echo("⏭️ 跳过游戏 QoS 配置")
        return
    if Cfg.AGGRESSIVE_MODE:
        echo("⏭️ 激进模式已开启，跳过游戏 QoS（互斥）")
        return

    echo("🎮 游戏低延迟 QoS 配置...")
    if not have_cmd("tc"):
        echo("  ⚠️ tc 命令不可用，跳过")
        return
    iface = detect_outbound_iface()
    if not iface:
        echo("  ⚠️ 无法检测出口网卡，跳过")
        return

    qos_scheme = "none"
    if ensure_cake_module() and tc_apply_cake(iface):
        qos_scheme = "cake"
        echo("  ✅ 方案 A：cake 已启用（按流隔离）")
        echo("    → 低速稀疏流（游戏 / 交互小包）自动先走，大流量不挤压它们")
    else:
        if have_cmd("tc"):
            echo("  ⚠️ cake 不可用，回退方案 B")
        if tc_apply_prio(iface):
            qos_scheme = "prio"
            echo("  ✅ 方案 B：prio + fq_codel 已启用")
            echo("    → band 0（高优先）：小 UDP 包；其余 fq_codel 按流公平")
        else:
            echo("  ⚠️ prio qdisc 设置失败，跳过游戏 QoS")
            return

    config_set("GAME_QOS_SCHEME", qos_scheme, only_if_exists=True)
    config_set("ADAPTIVE_QOS_MODE", Cfg.ADAPTIVE_QOS_MODE, only_if_exists=True)
    if Cfg.ADAPTIVE_QOS_MODE == "fixed_cake":
        echo("  ✅ 游戏 QoS 配置完成（固定 cake 模式，不自动切换）")
    else:
        echo(f"  ✅ 游戏 QoS 配置完成（方案: {qos_scheme}）")


# === 自适应 QoS：配置 + systemd 服务（守护逻辑见 AdaptiveQoS / --daemon）===
def _remember_adaptive():
    """菜单开关 + 1/2 档阈值落进 config：整套运行第一步会删 config，这里写回；守护关着时阈值也得记住，
       菜单要显示、以后打开开关也要用。"""
    config_set("ADAPTIVE_DAEMON", 1 if Cfg.ADAPTIVE_PREF else 0)
    if Cfg.ADAPTIVE_QOS_MODE == "adaptive":
        config_set("ADAPTIVE_QOS_THRESHOLD", Cfg.ADAPTIVE_QOS_THRESHOLD)


def setup_adaptive_qos():
    if not Cfg.ADAPTIVE_QOS:
        # 清理：之前启用过就停掉；停了也要 disable，免得开机又被拉起来
        if run(["systemctl", "is-active", ADAPTIVE_QOS_SERVICE], timeout=5).returncode == 0:
            run(["systemctl", "stop", ADAPTIVE_QOS_SERVICE], timeout=15)
            echo("🔄 自适应 QoS 已停止并关闭")
        run(["systemctl", "disable", ADAPTIVE_QOS_SERVICE], timeout=15)
        # 1/2 档守护关着（4.5.17 起的默认）：出口就用 fq——守护停在哪个模式（cake/prio）都换回来
        if Cfg.ADAPTIVE_QOS_MODE == "adaptive":
            iface = detect_outbound_iface()
            if iface and have_cmd("tc"):
                reset_root_qdisc(iface)
                echo(f"  ✅ 出口 {iface} 用 fq（自适应切换：关，菜单 12 → 7 可开）")
            config_set("GAME_QOS_SCHEME", "none", only_if_exists=True)
            config_set("ADAPTIVE_QOS_MODE", "adaptive", only_if_exists=True)
        _remember_adaptive()
        return

    echo("🔄 自适应 QoS 配置（流量自动切换）...")
    if not have_cmd("tc"):
        echo("  ⚠️ tc 命令不可用，跳过")
        return
    iface = detect_outbound_iface()
    if not iface:
        echo("  ⚠️ 无法检测出口网卡，跳过")
        return

    has_cake = run(["modprobe", "sch_cake"], timeout=10).returncode == 0
    ipt = saved_ipt_backend()
    ip6 = ip6_cmd_for(ipt) if ipt else ""

    write_text(ADAPTIVE_CONF, json.dumps({
        "iface": iface,
        "threshold": Cfg.ADAPTIVE_QOS_THRESHOLD,
        "interval": Cfg.ADAPTIVE_QOS_INTERVAL,
        "cooldown": Cfg.ADAPTIVE_QOS_COOLDOWN,
        "has_cake": has_cake,
        "ipt_backend": ipt,
        "ip6_cmd": ip6,
    }, indent=2, ensure_ascii=False) + "\n")

    write_text(f"/etc/systemd/system/{ADAPTIVE_QOS_SERVICE}.service", f"""\
[Unit]
Description=Net-Optimize Adaptive QoS Daemon (Python3)
After=network-online.target net-optimize.service
Wants=network-online.target

[Service]
Type=simple
ExecStart={PYTHON_BIN} {SCRIPT_PATH} --daemon
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
""")
    run(["systemctl", "daemon-reload"], timeout=30)
    run(["systemctl", "enable", f"{ADAPTIVE_QOS_SERVICE}.service"], timeout=15)
    run(["systemctl", "restart", f"{ADAPTIVE_QOS_SERVICE}.service"], timeout=15)

    config_set("ADAPTIVE_QOS", 1, only_if_exists=True)
    config_set("ADAPTIVE_QOS_MODE", "adaptive", only_if_exists=True)
    config_set("ADAPTIVE_QOS_IFACE", iface, only_if_exists=True)
    _remember_adaptive()

    echo("  ✅ 自适应 QoS 守护进程已启动")
    echo(f"    → 网卡: {iface}")
    echo(f"    → 阈值: {Cfg.ADAPTIVE_QOS_THRESHOLD // 1024} KB/s")
    echo(f"    → 采样: 每 {Cfg.ADAPTIVE_QOS_INTERVAL}s")
    echo("    → 流量 ≥ 阈值 → fq（抢带宽）")
    echo(f"    → 流量 < 阈值 → {'cake/prio' if has_cake else 'prio'}（游戏低延迟）")
    echo(f"    → 服务: systemctl status {ADAPTIVE_QOS_SERVICE}")


def cmd_adaptive_toggle(on):
    """菜单 12 → 7：只开 / 关自适应切换，不重跑整套优化（不动 sysctl、不碰 nginx / sing-box）。"""
    if not os.path.isfile(CONFIG_FILE):
        echo("⚠️ 还没跑过网络优化，先在菜单 12 选 1 / 2 / 3 跑一次")
        return
    self_install()          # 守护进程的 ExecStart 指向 SCRIPT_PATH，先把这一版落到那儿
    cfg = config_read()
    mode = cfg.get("ADAPTIVE_QOS_MODE", "adaptive")
    Cfg.ADAPTIVE_PREF = bool(on)
    Cfg.ADAPTIVE_QOS = bool(on) and mode == "adaptive"
    Cfg.ADAPTIVE_QOS_MODE = mode
    try:
        Cfg.ADAPTIVE_QOS_THRESHOLD = int(cfg.get("ADAPTIVE_QOS_THRESHOLD",
                                                 Cfg.ADAPTIVE_QOS_THRESHOLD))
    except ValueError:
        pass
    if mode != "adaptive":
        _remember_adaptive()
        echo(f"✔ 已记下：自适应切换{'开' if on else '关'}（当前是固定档，切回 1 / 2 档后生效）")
        return
    setup_adaptive_qos()
    echo(f"✔ 自适应切换已{'开' if on else '关'}")


# === 自适应 QoS 守护（--daemon 入口）===
class AdaptiveQoS:
    """自动根据出口流量切换 抢带宽(fq) ↔ 游戏低延迟(cake/prio)。可选，默认关（菜单 12 → 7）。"""

    def __init__(self, conf):
        self.iface = conf["iface"]
        self.threshold = conf["threshold"]
        self.interval = conf["interval"]
        self.cooldown_secs = conf.get("cooldown", 10)
        self.has_cake = conf.get("has_cake", False)
        self.ipt = conf.get("ipt_backend") or ""
        self.ip6 = conf.get("ip6_cmd") or ""
        if not self.ipt:
            self.ipt = next((c for c in V4_CMDS if have_cmd(c)), "")
        if not self.ip6:
            self.ip6 = next((c for c in V6_CMDS if have_cmd(c)), "")
        self.mode = "unknown"  # game / aggressive / unknown

        self.log = logging.getLogger("adaptive-qos")
        self.log.setLevel(logging.INFO)
        try:
            h = logging.handlers.SysLogHandler(address="/dev/log")
            h.ident = "adaptive-qos: "
            self.log.addHandler(h)
        except Exception:  # noqa
            logging.basicConfig(level=logging.INFO)

    @staticmethod
    def _read_stat(iface, name):
        try:
            with open(f"/sys/class/net/{iface}/statistics/{name}") as f:
                return int(f.read().strip())
        except Exception:  # noqa
            return 0

    def switch_to_game(self):
        if self.mode == "game":
            return
        if not (self.has_cake and tc_apply_cake(self.iface)):
            tc_apply_prio(self.iface)
        self.mode = "game"
        self.log.info("切换 → 游戏低延迟 (rate < %d B/s)", self.threshold)

    def switch_to_aggressive(self):
        if self.mode == "aggressive":
            return
        reset_root_qdisc(self.iface)      # 交还默认 fq（4.5.17 前是 pfifo_fast）
        self.mode = "aggressive"
        self.log.info("切换 → 抢带宽 (rate >= %d B/s)", self.threshold)

    def run_forever(self):
        cooldown_max = max(1, self.cooldown_secs // self.interval)
        self.log.info("启动: iface=%s threshold=%d interval=%d cooldown=%ds(%d ticks)",
                      self.iface, self.threshold, self.interval,
                      self.cooldown_secs, cooldown_max)
        clear_dscp_residue()              # 老版本的守护一直在补 AF41，换成新版后清一次
        self.switch_to_game()

        prev_rx = self._read_stat(self.iface, "rx_bytes")
        prev_tx = self._read_stat(self.iface, "tx_bytes")
        time.sleep(self.interval)
        cooldown_ticks = 0

        while True:
            rx = self._read_stat(self.iface, "rx_bytes")
            tx = self._read_stat(self.iface, "tx_bytes")
            # 入站/出站取最大值，任意方向达到阈值即触发抢带宽
            rate = max((rx - prev_rx) // self.interval,
                       (tx - prev_tx) // self.interval)
            prev_rx, prev_tx = rx, tx

            if rate >= self.threshold:
                cooldown_ticks = cooldown_max
                self.switch_to_aggressive()
            elif cooldown_ticks > 0:
                cooldown_ticks -= 1   # 冷却中：保持抢带宽
            else:
                self.switch_to_game()
            time.sleep(self.interval)


def cmd_daemon():
    try:
        with open(ADAPTIVE_CONF) as f:
            conf = json.load(f)
    except Exception as e:  # noqa
        print(f"❌ 读取配置失败: {e}", file=sys.stderr)
        sys.exit(1)
    qos = AdaptiveQoS(conf)
    try:
        qos.run_forever()
    except KeyboardInterrupt:
        qos.log.info("收到停止信号，退出")
    except Exception as e:  # noqa
        qos.log.error("守护进程异常: %s", e)
        sys.exit(1)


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



# === Nginx 官方源 / 双源共存 / 安装升级 / 自动更新（--nginx-upgrade 由 cron 调）===
NGINX_KEYRING = "/usr/share/keyrings/nginx-archive-keyring.gpg"
NGINX_OFFICIAL_LIST = "/etc/apt/sources.list.d/nginx-official.list"
NGINX_PIN = "/etc/apt/preferences.d/99-nginx-official"
NGINX_CRON = "/etc/cron.d/net-optimize-nginx-update"
SELFUPD_CRON = "/etc/cron.d/net-optimize-selfupdate"   # 脚本本体每月自更新（--self-update）

# 【谁在用这份 nginx】nginx 在这套东西里是共用件，但"共用"这件事以前只写在文档里，
# 机器上看不出来。这里按各家【实际会落盘的固定文件名】判断 —— 名字都是写死的，
# 不含域名，所以这份报告可以直接截图发人。
#
# 一个程序可能落好几个文件（节点就有伪装站和 SNI 分流两份），所以按程序分组、
# 按程序计数 —— 用户问的是"几个程序在用"，不是"几个文件"。
NGINX_CONSUMERS = (
    ("节点（伪装站 / ws 反代）", "/etc/nginx/conf.d/bgpeer.conf"),
    ("节点（SNI 分流 stream）", "/etc/nginx/bgpeer-stream.conf"),
    ("Emby 那套（443 反代）", "/etc/nginx/conf.d/media-stack.conf"),
)
# 上面每一项归属哪个程序（前缀相同的算同一个）
NGINX_CONSUMER_GROUP = {
    "/etc/nginx/conf.d/bgpeer.conf": "节点",
    "/etc/nginx/bgpeer-stream.conf": "节点",
    "/etc/nginx/conf.d/media-stack.conf": "Emby",
}


def cmd_nginx_upgrade(reboot_if_upgraded=False):
    """nginx 安装/升级（原 net-optimize-nginx-upgrade 脚本，输出进日志）。

       reboot_if_upgraded：只给每月 cron 的 --nginx-upgrade 入口开。真升级了
       （版本变了且 nginx -t 过）就自动重启一次，让优化参数也顺带完全生效；
       没升级的月份不白断连接（仓库主人 2026-12-14 确认）。手动跑优化 /
       --nginx-ensure 走默认 False，不自作主张重启。"""
    os.makedirs(os.path.dirname(NGINX_LOG), exist_ok=True)
    logf = open(NGINX_LOG, "a")

    def L(msg=""):
        logf.write(msg + "\n")
        logf.flush()

    def LR(r):
        if r.stdout.strip():
            L(r.stdout.rstrip())
        if r.stderr.strip():
            L(r.stderr.rstrip())

    def nginx_ver():
        if not have_cmd("nginx"):
            return ""
        return run(["nginx", "-v"], timeout=5).stderr.strip().split("/")[-1]

    L(f"========== {datetime.now().strftime('%F %T')} ==========")
    before = nginx_ver()
    L(f"[Before] nginx/{before}" if before else "[Before] Nginx 未安装")

    if not have_cmd("apt-get"):
        L("非 APT 系统，跳过")
        return
    if have_cmd("dpkg"):
        run(["dpkg", "--configure", "-a"], timeout=600,
            env_extra={"DEBIAN_FRONTEND": "noninteractive"})

    if apt(["update", "-y"]).returncode != 0:
        L("⚠️ apt-get update 失败，继续尝试使用现有缓存")

    if have_cmd("nginx"):
        L("检测到 Nginx：执行自动升级")
        pkgs = ["nginx"]
        r = run(["dpkg-query", "-W", "-f=${Status}", "nginx-common"], timeout=10)
        if "install ok installed" in r.stdout:
            pkgs.append("nginx-common")
        r = apt(["install", "--only-upgrade", "-y"] + pkgs)
        LR(r)
        if r.returncode != 0:
            L("⚠️ Nginx 升级失败或当前暂无可升级版本")
    else:
        L("未检测到 Nginx：开始自动安装")
        r = apt(["install", "-y", "nginx"])
        LR(r)
        if r.returncode != 0:
            L("❌ Nginx 安装失败")
            L("")
            return
        run(["systemctl", "enable", "nginx"], timeout=15)
        run(["systemctl", "start", "nginx"], timeout=30)

    t_ok = False
    if have_cmd("nginx"):
        if run(["nginx", "-t"], timeout=15).returncode == 0:
            t_ok = True
            if run(["systemctl", "reload", "nginx"], timeout=30).returncode != 0:
                run(["systemctl", "restart", "nginx"], timeout=30)
            L("✅ nginx -t 通过，已 reload/restart")
        else:
            L("⚠️ nginx -t 失败，为避免中断服务，不执行 reload")
            LR(run(["nginx", "-t"], timeout=15))
        after = nginx_ver()
        L(f"[After] nginx/{after}")
        L("----- apt-cache policy nginx -----")
        pol = run(["apt-cache", "policy", "nginx"], timeout=30).stdout.splitlines()
        L("\n".join(pol[:35]))
        if reboot_if_upgraded and before and after and before != after and t_ok:
            L(f"🔄 nginx 已升级 {before} → {after}，自动重启一次（优化参数顺带完全生效）")
            L("")
            logf.close()
            run(["reboot"], timeout=10)
            return
    L("")
    logf.close()


_APT_SRC_EXT = (".list", ".sources")
_DISABLED_SUFFIX_RE = re.compile(r"(\.disabled\.[0-9-]+)+$")


def _apt_ondrej_nginx_files():
    """还在【生效中】的 ondrej/nginx 源文件。

    【只认 .list / .sources】apt 只读这两种后缀；禁用过的文件叫
    xxx.sources.disabled.<ts>，本来就不该再被算进来。

    【原来这里是个会自己撑爆的 bug】老版用 *ondrej*nginx* 一把捞，把已经禁用的
    也捞了回来 —— 于是 has_ondrej 永远为真、每跑一次就再给同一个文件接一截
    .disabled.<ts>，文件名一次长 24 个字符。现场那台堆到第九层撞上 255 字节上限，
    os.rename 抛 ENAMETOOLONG，把整个优化流程打断在 nginx 这一步。
    """
    out = []
    for f in sorted(glob.glob("/etc/apt/sources.list.d/*")):
        if not f.endswith(_APT_SRC_EXT):
            continue
        b = os.path.basename(f)
        if ("ondrej" in b and "nginx" in b) or \
                "ppa.launchpadcontent.net/ondrej/nginx" in read_text(f):
            out.append(f)
    return out


def _tidy_disabled_apt_sources():
    """把历史上反复改名堆出来的超长文件名收回单层（只留最早那次的时间戳）。

    glob 修好之后不会再长，但已经长出来的那个名字会一直挂在那儿 —— 而且只要它还
    在，任何再对它做 rename 的代码都会继续撞 ENAMETOOLONG。
    """
    for f in glob.glob("/etc/apt/sources.list.d/*.disabled.*"):
        marks = re.findall(r"\.disabled\.[0-9-]+", f)
        if len(marks) <= 1:
            continue                                   # 已经是单层
        tidy = _DISABLED_SUFFIX_RE.sub(marks[0], f)     # 留最早那次
        try:
            if os.path.exists(tidy):
                _rm(f)
            else:
                os.rename(f, tidy)
                echo(f"  🧹 收拢重复的禁用后缀：{os.path.basename(tidy)}")
        except OSError as e:
            echo(f"  ⚠️ 收拢 {os.path.basename(f)[:40]}... 失败：{e}")


def fix_nginx_repo(install_if_missing=False):
    """配 nginx.org 官方源；已装 nginx 就升级并挂月度自动升级。

    【nginx 在这套东西里是共用件】真正用它的是节点（伪装站 80/443、SNI 分流的
    stream+ssl_preread）和 Emby 那套（443 反代）。谁先需要谁装，但都走这一个函数，
    于是无论先装节点还是先跑网络优化，拿到的都是同一个源的同一份 nginx，也都挂上
    同一个月度升级。

    install_if_missing：
      False（网络优化主流程）—— 没装 nginx 就只把源配好，不主动安装。往一台
            只想调内核参数的机器上塞一个监听 80 的 web 服务，不是用户点「网络优化」
            时预期的事；而源配好了不装任何东西、也不起任何服务，纯粹是为了后面
            真要装的时候能拿到官方版本。
      True （--nginx-ensure，由 xy-installer 在真的需要 nginx 时调用）——
            没装就装上。这时候是「有功能需要它」，装才是对的。

    【月度 cron 只在 nginx 真的装了之后才写】不然那条 cron 每月会把 nginx 装上来，
    等于把上面这条克制绕过去了。
    """
    if not Cfg.ENABLE_NGINX_REPO:
        echo("⏭️ 跳过 Nginx 管理")
        return
    if not have_cmd("apt-get"):
        echo("ℹ️ 非 APT 系统，跳过 Nginx 管理")
        return
    if Cfg.SKIP_APT:
        echo("⏭️ SKIP_APT=1，跳过 Nginx 安装/升级/源配置")
        return

    echo("🌐 Nginx 官方源 / 双源共存 / 安装升级 / 自动更新配置...")
    distro, codename = detect_distro()
    if codename == "unknown" and have_cmd("lsb_release"):
        codename = run(["lsb_release", "-sc"], timeout=10).stdout.strip() or "unknown"
    if codename == "unknown":
        echo("⚠️ 无法识别系统 codename，跳过 nginx.org 官方源配置，仅尝试系统源安装/升级")

    check_dpkg_clean()
    apt(["update", "-y"])
    apt(["install", "-y", "--no-install-recommends", "ca-certificates", "curl",
         "gnupg", "lsb-release", "apt-transport-https"])

    ts = datetime.now().strftime("%Y-%m-%d-%H%M%S")
    # 1) 清理明显错误的 nginx 源
    nginx_sources_selfheal(distro)

    # 2) 配置 nginx.org 官方 mainline 源 + Pin 1001
    #    仓库主人 10/25：默认用主线（mainline，1.31.x）——最新功能+性能，安全修复也先到这条，
    #    nginx.org 官方也推荐大多数人用它；老机器从 stable(1.30.x) 月度升级时自动切到主线（升级，apt 直接处理）。
    base = "https://nginx.org/packages/mainline/" + ("ubuntu" if distro == "ubuntu" else "debian")
    if codename != "unknown":
        if not (os.path.isfile(NGINX_KEYRING) and os.path.getsize(NGINX_KEYRING) > 0):
            r = sh("curl -fsSL https://nginx.org/keys/nginx_signing.key | "
                   f"gpg --dearmor -o {NGINX_KEYRING}.tmp", timeout=60)
            if r.returncode == 0:
                os.replace(f"{NGINX_KEYRING}.tmp", NGINX_KEYRING)
                os.chmod(NGINX_KEYRING, 0o644)
                echo("✅ 已写入 nginx.org 官方 keyring")
            else:
                try:
                    os.remove(f"{NGINX_KEYRING}.tmp")
                except Exception:  # noqa
                    pass
                echo("⚠️ nginx.org keyring 获取失败，后续将尝试使用系统已有源")
        else:
            echo("ℹ️ nginx.org keyring 已存在")

        repo_cn = nginx_repo_codename(base, codename, distro) \
            if os.path.isfile(NGINX_KEYRING) and os.path.getsize(NGINX_KEYRING) > 0 else ""
        if repo_cn:
            write_text(NGINX_OFFICIAL_LIST,
                       "# Net-Optimize: nginx.org official mainline repo\n"
                       f"deb [signed-by={NGINX_KEYRING}] {base} {repo_cn} nginx\n")
            write_text(NGINX_PIN,
                       "Package: nginx*\nPin: origin nginx.org\nPin-Priority: 1001\n")
            if repo_cn == codename:
                echo(f"✅ 已配置 nginx.org 官方源：{base} {codename}")
            elif nginx_borrow_ok():
                echo(f"✅ nginx.org 还没出 {codename} 的包，借用 {repo_cn} 的（新系统装得上，已模拟安装确认）")
            else:
                _rm(NGINX_OFFICIAL_LIST); _rm(NGINX_PIN)
                apt(["update", "-y"])
                echo(f"ℹ️ nginx.org 还没出 {codename} 的包，借 {repo_cn} 的也装不上：先用系统自带的 nginx")
            if os.path.isfile(NGINX_PIN):
                echo("✅ 已设置 nginx.org Pin=1001，官方源优先")

    # 3) ondrej/nginx PPA：可用保留，失效禁用（仅 Ubuntu）
    # 【整段包起来】这一步纯属给 apt 清场，出什么岔子都不该把整个内核调优打断 ——
    # 现场就是在这儿抛 ENAMETOOLONG，把后面几步全带停了。
    if distro != "ubuntu":
        echo("ℹ️ 非 Ubuntu 系统，跳过 ondrej/nginx PPA 检查")
    else:
        try:
            _tidy_disabled_apt_sources()
            actives = _apt_ondrej_nginx_files()
            if not actives:
                echo("ℹ️ 未检测到生效中的 ondrej/nginx PPA，仅用 nginx.org 官方源 + 系统源")
            else:
                ppa_codename = run(["lsb_release", "-sc"],
                                   timeout=10).stdout.strip() or codename
                url = (f"https://ppa.launchpadcontent.net/ondrej/nginx/ubuntu/"
                       f"dists/{ppa_codename}/Release")
                if sh(f"curl -fsSL --max-time 8 {shlex.quote(url)} >/dev/null",
                      timeout=15).returncode == 0:
                    echo("ℹ️ 已检测到 ondrej/nginx PPA 源，可用，共存保留")
                else:
                    for f in actives:
                        os.rename(f, f"{f}.disabled.{ts}")
                    echo(f"ℹ️ ondrej/nginx PPA 已失效，已禁用 {len(actives)} 个源文件，"
                         "避免污染 apt update")
        except Exception as e:  # noqa
            echo(f"⚠️ 处理 ondrej/nginx PPA 时出错，已跳过（不影响其余优化）：{e}")

    # 4) 装了才升级；没装且调用方没要求装，就到此为止
    if not have_cmd("nginx") and not install_if_missing:
        echo("ℹ️ 本机没有 nginx —— 官方源已配好，但不主动安装")
        echo("  真正需要 nginx 的是节点的伪装站 / SNI 分流、以及 Emby 的 443 反代；")
        echo("  装它们的时候会自己把 nginx 装上，并挂上每月自动升级。")
        _rm(NGINX_CRON)      # 之前版本可能留了一条，会每月自作主张把 nginx 装回来
        return

    echo("🔄 执行本次 Nginx 安装/升级检查...")
    cmd_nginx_upgrade()

    # 5) 不执行主脚本时，每月 1 号北京时间 03:10 自动更新。
    #    【只在 nginx 确实装上了之后才写】装失败还挂 cron 的话，等于每月重试安装。
    if have_cmd("nginx"):
        write_nginx_cron()
        echo("✅ 已配置 Nginx 自动更新 cron：北京时间每月 1 号 03:10")
        ver = run(["nginx", "-v"], timeout=5).stderr.strip().split("/")[-1]
        echo(f"✅ 当前 Nginx 版本：{ver}")
    else:
        # 【装失败就别挂 cron】挂了只是每月重试安装，而且是在没人看的时候重试
        echo(f"⚠️ Nginx 仍未安装成功，不挂月度升级 cron，请查看：{NGINX_LOG}")
    echo(f"🔎 查看日志：tail -n 80 {NGINX_LOG}")


# === DHCP 续约后恢复 initcwnd（--reapply-initcwnd，由 networkd-dispatcher 调）===
# nginx.org 还没出包的新系统（刚发布的 Ubuntu 非 LTS，如 26.10 stonking）借这些代号的包：新的在前。
# 10/29 GCP 上 Ubuntu 26.10 借 noble 的 1.31.8 实测装得上、nginx -t 通过。
NGINX_BORROW_CODENAMES = {"ubuntu": ["noble", "jammy"], "debian": ["trixie", "bookworm"]}


def nginx_repo_codename(base, codename, distro):
    """nginx.org 官方源该写哪个发行版代号：有这个系统自己的就用它；没有（以前照写，apt update 每次都报错、
       退回装系统自带的稳定版）就借最近的长期支持版；都探不到（多半是连不上 nginx.org）返回 ""、不动现有的源。"""
    def has(c):
        url = f"{base}/dists/{c}/Release"
        return sh(f"curl -fsSI --max-time 8 {shlex.quote(url)} >/dev/null", timeout=15).returncode == 0
    if has(codename):
        return codename
    for c in NGINX_BORROW_CODENAMES.get(distro, []):
        if c != codename and has(c):
            return c
    echo("⚠️ 连不上 nginx.org，官方源这次不动")
    return ""


def nginx_borrow_ok():
    """借来的源真装得上吗：apt update 后模拟安装 nginx（-s 什么都不改）。老系统借新版本的包，依赖（glibc 等）对不上会在这里失败。"""
    if apt(["update", "-y"]).returncode != 0:
        return False
    return apt(["install", "-s", "nginx"], timeout=120).returncode == 0


def cmd_reapply_initcwnd():
    cfg = config_read()
    if cfg.get("ENABLE_INITCWND", "1") != "1":
        return
    cwnd = cfg.get("INITCWND", "20")
    if cwnd == "0":
        return
    apply_initcwnd_routes(cwnd)
    logger_msg(f"initcwnd={cwnd} re-applied on "
               f"{cfg.get('CLAMP_IFACE', 'unknown')} (networkd-dispatcher)")


# === 开机自启服务（--boot 入口 + systemd 单元 + dispatcher 钩子）===
def install_boot_service():
    if not Cfg.APPLY_AT_BOOT:
        echo("⏭️ 跳过开机自启配置")
        return
    echo("🛠️ 配置开机自启动服务...")

    write_text("/etc/systemd/system/net-optimize.service", f"""\
[Unit]
Description=Net-Optimize Ultimate Boot Optimization
After=network-online.target systemd-sysctl.service cloud-init.service
Wants=network-online.target

[Service]
Type=oneshot
ExecStart={PYTHON_BIN} {SCRIPT_PATH} --boot
RemainAfterExit=yes
StandardOutput=journal
TimeoutSec=45

[Install]
WantedBy=multi-user.target
""")
    run(["systemctl", "daemon-reload"], timeout=30)
    run(["systemctl", "enable", "net-optimize.service"], timeout=15)

    # networkd-dispatcher hook：DHCP 续约后自动恢复 initcwnd（无需重启）
    hook = "/etc/networkd-dispatcher/routable.d/50-initcwnd"
    write_text(hook,
               "#!/bin/sh\n"
               "# networkd-dispatcher hook: re-apply initcwnd after DHCP renewal\n"
               f"exec {PYTHON_BIN} {SCRIPT_PATH} --reapply-initcwnd\n", exe=True)
    echo("✅ networkd-dispatcher hook 已安装（DHCP 续约自动恢复 initcwnd）")

    # 持久化当前 iptables 规则（保留 nat 表端口跳跃规则，供开机恢复用）
    if have_cmd("netfilter-persistent"):
        run(["netfilter-persistent", "save"], timeout=60)
        echo("✅ iptables 规则已持久化（nat 端口跳跃将在重启后自动恢复）")
    write_selfupd_cron()        # 脚本本体每月自更新（只换文件、不碰服务，不影响播放）
    echo("✅ 开机自启服务配置完成")


def write_nginx_cron():
    """每月 1 号北京 03:10 升级 nginx 的 cron。内容没变不重写。

    原来写的是 CRON_TZ=Asia/Shanghai —— Debian/Ubuntu 的 cron 不认这一行，实际按本机时区跑
    （UTC 机器上变成北京 11:10）。改成本机时刻 + 北京时间核对，见 bj_cron_lines。"""
    lines, times = bj_job_lines(3, 10, "nginx-upgrade", f"{PYTHON_BIN} {SCRIPT_PATH} --nginx-upgrade", day=1)
    txt = ("SHELL=/bin/bash\n"
           "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin\n"
           "# Net-Optimize: monthly nginx upgrade, nginx.org Pin=1001"
           f"（北京时间每月 1 号 03:10 = 本机 {' / '.join(f'{h:02d}:{m:02d}' for h, m in times)}）\n"
           + "".join(l + "\n" for l in lines))
    if read_text(NGINX_CRON) != txt:
        write_text(NGINX_CRON, txt)


def write_selfupd_cron():
    """脚本本体每月 1 号北京 03:05 自更新的 cron（--self-update，进排队器）。内容没变不重写。
       跟 nginx 月度升级并列：有的人装好就不进菜单了，脚本修的 bug / 加的兜底一直用不上。
       【排在 03:10 nginx 升级前面】仓库主人 10/25：原来 03:40，nginx 升级用的是上个月的脚本。
       两条都进排队器、按登记先后跑，03:05 先登记就一定先跑完（03:00 规则刷新拖久了也一样）。
       【更新不影响播放】--self-update 只换 /usr/local/sbin 的 .py 文件，不 apply sysctl、
       不 restart nginx/sing-box、不动 conntrack；只有自适应 QoS 守护进程会在出口闲着时重启一下（见 restart_qos_if_idle）。"""
    lines, times = bj_job_lines(3, 5, "netopt-selfupd", f"{PYTHON_BIN} {SCRIPT_PATH} --self-update", day=1)
    txt = ("SHELL=/bin/bash\n"
           "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin\n"
           "# Net-Optimize: monthly script self-update (--self-update)"
           f"（北京时间每月 1 号 03:05 = 本机 {' / '.join(f'{h:02d}:{m:02d}' for h, m in times)}）\n"
           + "".join(l + "\n" for l in lines))
    if read_text(SELFUPD_CRON) != txt:
        write_text(SELFUPD_CRON, txt)


def cmd_self_update():
    """只把脚本本体更到最新，不重跑优化、不碰任何服务（月度 cron 调；也可手动跑）。
       auto_update：有新版→SHA256 校验通过→替换并 execv(--self-update)（再进来版本就一致、原样返回）；
       没新版→原样返回。顺手把月度自更新 cron 补上（第一次手动跑 --self-update 就把定时装好）。"""
    require_root()
    auto_update(["--self-update"])     # 有更新会 execv 换上新版再回到这里
    try:
        write_selfupd_cron()
    except Exception:  # noqa
        pass
    echo(f"net-optimize 已是最新 v{VERSION}")
    if os.environ.get("NETOPT_JUST_UPDATED"):
        restart_qos_if_idle()


def _iface_rate(iface, secs=5):
    """出口这几秒的速率（入 / 出取大的，B/s）。"""
    def rd(n):
        try:
            with open(f"/sys/class/net/{iface}/statistics/{n}") as f:
                return int(f.read())
        except (OSError, ValueError):
            return 0
    rx, tx = rd("rx_bytes"), rd("tx_bytes")
    time.sleep(secs)
    return max(rd("rx_bytes") - rx, rd("tx_bytes") - tx) // secs


def restart_qos_if_idle(tries=10, gap=60):
    """脚本换了新版，自适应 QoS 守护进程还在跑旧代码（常驻进程，换文件不会自己换）→ 出口闲着时重启它。
       仓库主人 10/25：「两个都做吧」（QoS 跟着换新版 + 自更新挪到 nginx 升级前）。
       【为什么要等闲着】重启后它会重新下一遍出口的 tc 队列规则，正在大流量的那一刻换队列可能丢几个包；
       闲着的判据跟它自己切模式用的同一个阈值。等 tries 轮还忙就不动 —— 下次开机自然是新版。
       返回 True = 重启了。"""
    if run(["systemctl", "is-active", ADAPTIVE_QOS_SERVICE], timeout=5).returncode != 0:
        return False
    try:
        with open(ADAPTIVE_CONF) as f:
            conf = json.load(f)
        iface, thr = conf["iface"], int(conf.get("threshold", 1048576))
    except Exception:  # noqa
        return False
    for i in range(tries):
        if _iface_rate(iface) < thr:
            run(["systemctl", "restart", ADAPTIVE_QOS_SERVICE], timeout=30)
            echo("✅ 自适应 QoS 已换成新版")
            return True
        if i < tries - 1:
            time.sleep(gap)
    echo("⚠️ 出口一直忙，自适应 QoS 没重启（下次开机换成新版）")
    return False


def heal_overcommit():
    """老版本（≤4.5.22）没装容器的机器写的是 vm.overcommit_memory = 2：Go 写的节点进程一多就 fork 不出来、
       整台卡死（见 write_sysctl_conf 里的注释）。sysctl 文件里改回 0、去掉 ratio，当场也写 0。幂等。"""
    txt = read_text(SYSCTL_AUTH_FILE)
    if re.search(r"(?m)^[ \t]*vm\.overcommit_memory[ \t]*=[ \t]*2[ \t]*$", txt):
        txt = re.sub(r"(?m)^[ \t]*vm\.overcommit_memory[ \t]*=.*$", "vm.overcommit_memory = 0", txt)
        txt = re.sub(r"(?m)^[ \t]*vm\.overcommit_ratio[ \t]*=.*\n?", "", txt)
        write_text(SYSCTL_AUTH_FILE, txt)
    if read_text("/proc/sys/vm/overcommit_memory").strip() == "2":
        write_proc("/proc/sys/vm/overcommit_memory", 0)
        return True
    return False


def cmd_boot_apply():
    """开机恢复（原 net-optimize-apply）：不因单步失败中断。"""
    lock = open("/var/run/net-optimize-apply.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        echo(f"[{datetime.now()}] net-optimize-apply: 另一实例正在运行，跳过")
        return

    cfg = config_read()

    # 老装机那条 nginx 月度 cron 是 CRON_TZ 写法（Debian 不认）；开机顺手换成能用的，改过时区也一起对齐
    if os.path.isfile(NGINX_CRON):
        try:
            write_nginx_cron()
        except Exception:
            pass
    try:                        # 老装机没有月度自更新 cron，开机顺手补上
        write_selfupd_cron()
    except Exception:
        pass

    # 模块 + sysctl
    for module in read_text(MODULES_FILE).split():
        run(["modprobe", module], timeout=10)
    heal_overcommit()                       # 老版本写的 overcommit=2 先改掉，再让 sysctl --system 读
    run(["sysctl", "-e", "--system"], timeout=60)

    # 强制覆盖 rp_filter（防止 cloud-init/systemd-networkd 按接口覆盖）
    rp = cfg.get("RP_FILTER", "2")
    for p in glob.glob("/proc/sys/net/ipv4/conf/*/rp_filter"):
        write_proc(p, rp)

    # conntrack 触发（INVALID -> DROP + 出站触发计数）
    conntrack_invalid_drop_rules()

    # 【网卡 offload：开机也要自己打一遍，别只指望 udev】现场对比出来的：
    # ens3 那台重启后 UDP GRO 是 on，eth0 那台是 off —— 同一份 udev 规则、同一个版本。
    # 见 apply_offload_runtime 的注释。这一步幂等，多打一遍没有副作用。
    if Cfg.ENABLE_NIC_OFFLOAD and have_cmd("ethtool"):
        _if = detect_outbound_iface()
        if _if:
            _n, _ugro = apply_offload_runtime(_if)
            logger_msg(f"boot: offload {_if} 开了 {_n} 项，UDP GRO 转发="
                       f"{'on' if _ugro else 'off'}")
    if have_cmd("curl"):
        run(["curl", "-4I", "https://1.1.1.1", "--max-time", "3"], timeout=10)
        run(["curl", "-4I", "https://www.google.com", "--max-time", "3"], timeout=10)

    # 清理 netfilter-persistent 保存的 mangle 规则（保留 nat 表端口跳跃）
    list(strip_persistent_mangle())

    if os.path.isfile(CONFIG_FILE):
        ipt = cfg.get("IPT_BACKEND", "iptables")
        if not have_cmd(ipt):
            ipt = "iptables"
        iface = cfg.get("CLAMP_IFACE", "")
        ip6 = ip6_cmd_for(ipt)

        # 第一步：只清本脚本自己写过的 mangle 规则（TCPMSS + 老版本 DSCP），
        # 别 -F 整表 flush——别的软件的 POSTROUTING 规则不能动
        for m in ("ip_tables", "iptable_mangle", "ip6_tables", "ip6table_mangle"):
            run(["modprobe", m], timeout=10)
        logger_msg(f"BOOT: 清理前 TCPMSS={ipt_count('iptables-legacy', PAT_TCPMSS)}")
        ipt_clear(V4_CMDS + V6_CMDS, PAT_OWN_MANGLE)
        logger_msg(f"BOOT: 清理后 TCPMSS={ipt_count('iptables-legacy', PAT_TCPMSS)}")

        # 第二步：写入 MSS Clamping（IPv4 + IPv6）
        if cfg.get("ENABLE_MSS_CLAMP", "0") == "1":
            mss = int(cfg.get("MSS_VALUE", str(MSS_FALLBACK)))  # 老配置没这一项：路径 MTU 未知，保守兜底
            if have_cmd(ipt):
                apply_one_tcpmss(ipt, iface, mss)
            if ip6 and have_cmd(ip6):
                apply_one_tcpmss(ip6, iface, mss - 20)

        # （4.5.17 起不再写 DSCP EF：上面的清理已把老版本的清掉）
        logger_msg(f"BOOT: add后 TCPMSS={ipt_count('iptables-legacy', PAT_TCPMSS)}")

        # initcwnd（IPv6 RA 路由可能开机后几秒才到，等待最多 10 秒）
        cwnd = cfg.get("INITCWND", "20")
        r = run(["ip", "-4", "route", "show", "default"], timeout=5)
        if r.stdout.strip():
            parts = shlex.split(strip_route_params(r.stdout.splitlines()[0]))
            run(["ip", "route", "change"] + parts +
                ["initcwnd", cwnd, "initrwnd", cwnd], timeout=5)
        gw6 = ""
        for _ in range(10):
            r6 = run(["ip", "-6", "route", "show", "default"], timeout=5)
            if r6.stdout.strip():
                gw6 = r6.stdout.splitlines()[0]
                break
            time.sleep(1)
        if gw6:
            parts6 = shlex.split(strip_route_params(gw6))
            run(["ip", "-6", "route", "change"] + parts6 +
                ["initcwnd", cwnd, "initrwnd", cwnd], timeout=5)

        # 游戏 QoS 恢复（只有「3 固定 cake」档会记 cake / prio；4.5.17 起不再恢复 AF41 标记）
        scheme = cfg.get("GAME_QOS_SCHEME", "none")
        if scheme == "cake" and iface and iface != "unknown":
            run(["modprobe", "sch_cake"], timeout=10)
            tc_apply_cake(iface)
        elif scheme == "prio" and iface and iface != "unknown":
            tc_apply_prio(iface)

        # 最终去重（兜底：所有后端 TCPMSS 只保留 1 条）
        for cmd in V4_CMDS + V6_CMDS:
            ipt_dedup(cmd, PAT_TCPMSS)

    logger_msg(f"BOOT: 最终 TCPMSS={ipt_count('iptables-legacy', PAT_TCPMSS)}")
    echo(f"[{datetime.now()}] Net-Optimize v{VERSION} 开机优化完成")


# === 状态检查 ===
def print_status():
    cfg = config_read()
    echo("")
    echo("==================== 优 化 状 态 报 告 ====================")

    echo("📊 基 础 状 态 :")
    if Cfg.AGGRESSIVE_MODE:
        echo(f"  ⚡ {'激进模式':<20} : 已开启")
    echo(f"  {'TCP 拥塞算法':<22} : {cc_label(get_sysctl('net.ipv4.tcp_congestion_control'))}")
    echo(f"  {'默认队列':<22} : {get_sysctl('net.core.default_qdisc')}")
    try:
        import resource
        nofile = resource.getrlimit(resource.RLIMIT_NOFILE)[0]
    except Exception:  # noqa
        nofile = "N/A"
    echo(f"  {'文件句柄限制':<22} : {nofile}")
    echo(f"  {'rmem_default':<22} : {get_sysctl('net.core.rmem_default')} bytes")
    echo(f"  {'tcp_window_scaling':<22} : {get_sysctl('net.ipv4.tcp_window_scaling')}")
    echo(f"  {'tcp_sack':<22} : {get_sysctl('net.ipv4.tcp_sack')}")
    echo(f"  {'tcp_notsent_lowat':<22} : {get_sysctl('net.ipv4.tcp_notsent_lowat')}")
    echo("")

    echo("🌐 网 络 状 态 :")
    echo(f"  {'IP 转发':<22} : {get_sysctl('net.ipv4.ip_forward')}")
    echo(f"  {'rp_filter':<22} : {get_sysctl('net.ipv4.conf.all.rp_filter')}")
    echo(f"  {'IPv6 禁用':<22} : {get_sysctl('net.ipv6.conf.all.disable_ipv6')}")
    echo(f"  {'TCP ECN':<22} : {get_sysctl('net.ipv4.tcp_ecn')}")
    echo(f"  {'TCP FastOpen':<22} : {get_sysctl('net.ipv4.tcp_fastopen')}")
    echo("")

    echo("🔗 连 接 跟 踪 (conntrack):")
    if conntrack_available():
        echo("  ✅ conntrack 可用（模块或内建）")
        echo(f"  {'nf_conntrack_max':<30} : {get_sysctl('net.netfilter.nf_conntrack_max')}")
        echo(f"  {'udp_timeout':<30} : {get_sysctl('net.netfilter.nf_conntrack_udp_timeout')}")
        echo(f"  {'udp_timeout_stream':<30} : "
             f"{get_sysctl('net.netfilter.nf_conntrack_udp_timeout_stream')}")
        echo(f"  {'tcp_timeout_established':<30} : "
             f"{get_sysctl('net.netfilter.nf_conntrack_tcp_timeout_established')}")
        if have_cmd("conntrack"):
            r = run(["conntrack", "-C"], timeout=10)
            echo(f"  {'总连接数 (conntrack -C)':<30} : "
                 f"{r.stdout.strip() if r.returncode == 0 else 'N/A'}")
        if os.path.isfile("/proc/net/nf_conntrack"):
            lines = read_text("/proc/net/nf_conntrack").splitlines()
            tcp_c = sum(1 for l in lines if l.startswith("tcp"))
            udp_c = sum(1 for l in lines if l.startswith("udp"))
            total_c = len(lines)
            echo("  /proc 表记录数:")
            echo(f"    TCP entries = {tcp_c}")
            echo(f"    UDP entries = {udp_c}")
            echo(f"    Other       = {max(total_c - tcp_c - udp_c, 0)}")
            echo(f"    Total       = {total_c}")
        else:
            echo("  ℹ️ /proc/net/nf_conntrack 不存在（可能是 nft / 内核暴露差异）")
        if have_cmd("lsmod"):
            if re.search(r"^nf_conntrack", run(["lsmod"], timeout=10).stdout, re.M):
                echo("  ✅ lsmod 可见 nf_conntrack（非内建）")
            else:
                echo("  ℹ️ lsmod 未显示 nf_conntrack（可能是内建，正常）")
    else:
        echo("  ⚠️ conntrack 不可用（内核未启用 netfilter conntrack）")
    echo("")

    echo("🎮 游戏 QoS 状态:")
    scheme = cfg.get("GAME_QOS_SCHEME", "none")
    iface = detect_outbound_iface()
    if scheme == "cake":
        echo("  ✅ 方案: cake diffserv4（4 档自动分流）")
        if iface:
            out = run(["tc", "-s", "qdisc", "show", "dev", iface], timeout=5).stdout
            echo("\n".join(out.splitlines()[:5]))
    elif scheme == "prio":
        echo("  ✅ 方案: prio + fq_codel（3 档手动分流）")
        if iface:
            echo("  tc qdisc:")
            out = run(["tc", "qdisc", "show", "dev", iface], timeout=5).stdout
            echo("\n".join(out.splitlines()[:8]))
    else:
        echo("  ℹ️ 未固定（出口用 fq；只有「3 固定 cake」档会固定挂 cake/prio）")

    aq_mode = cfg.get("ADAPTIVE_QOS_MODE", "adaptive")
    if aq_mode == "fixed_cake":
        echo("\n📌 QoS 模式：固定 cake（不自动切换，始终游戏低延迟）")
    elif aq_mode == "fixed_burst":
        echo("\n📌 QoS 模式：纯暴力发包（固定 fq + 激进参数，不切换）")
    elif run(["systemctl", "is-active", ADAPTIVE_QOS_SERVICE], timeout=5).returncode == 0:
        echo("\n🔄 自适应 QoS：运行中")
        echo(f"  → 阈值: {Cfg.ADAPTIVE_QOS_THRESHOLD // 1024} KB/s  "
             f"采样: {Cfg.ADAPTIVE_QOS_INTERVAL}s")
        echo("  → 高流量→fq(抢带宽)  低流量→cake/prio(游戏低延迟)")
    else:
        echo("\n📌 QoS 模式：fq 按流公平（自适应切换：关）")
    echo("")

    echo("📡 MSS Clamping 规则:")
    found = False
    for cmd in V4_CMDS:
        if not have_cmd(cmd):
            continue
        r = run([cmd, "-t", "mangle", "-L", "POSTROUTING", "-n", "-v"], timeout=5)
        if "TCPMSS" in r.stdout:
            echo(f"  ✅ 后端: {cmd}")
            for line in r.stdout.splitlines():
                if re.search(r"Chain|pkts|bytes|TCPMSS", line):
                    echo(line)
            found = True
            break
    if not found:
        echo("  ⚠️ 未找到 MSS 规则（所有后端均未检测到）")
    echo("")

    echo("💻 系 统 信 息 :")
    echo(f"  {'内核版本':<14} : {run(['uname', '-r'], timeout=5).stdout.strip()}")
    did, codename = detect_distro()
    echo(f"  {'发行版':<14} : {did}:{codename}")
    free = run(["free", "-h"], timeout=5).stdout
    m = re.search(r"^Mem:\s+(\S+)(?:\s+\S+){4}\s+(\S+)", free, re.M)
    if m:
        echo(f"  {'内存':<14} : {m.group(1)}")
        echo(f"  {'可用内存':<14} : {m.group(2)}")
    echo("=========================================================")
    echo("")


# === 完整卸载/重置（--reset，原 net-optimize-reset.sh 移植）===
def _rm(path):
    try:
        os.remove(path)
        return True
    except OSError:
        return False


def cmd_reset():
    echo("🧹 开始清除所有 Net-Optimize 配置...")
    echo("=" * 60)

    # [1] systemd 服务
    echo("🔧 [1] 清理 systemd 服务...")
    for svc in (f"{BOOT_SERVICE}.service", f"{ADAPTIVE_QOS_SERVICE}.service"):
        run(["systemctl", "stop", svc], timeout=15)
        run(["systemctl", "disable", svc], timeout=15)
        _rm(f"/etc/systemd/system/{svc}")
        echo(f"  ✅ 已移除 {svc}")
    run(["systemctl", "daemon-reload"], timeout=30)

    # [2] 网卡 tc qdisc
    echo("🔧 [2] 重置网卡 tc qdisc...")
    iface = detect_outbound_iface()
    if iface and have_cmd("tc"):
        run(["tc", "qdisc", "del", "dev", iface, "root"], timeout=5)
        echo(f"  ✅ 已重置 {iface} qdisc（恢复内核默认）")
    else:
        echo("  ℹ️ 无法检测出口网卡，跳过 qdisc 重置")

    # [3] iptables 规则（TCPMSS + DSCP + INVALID DROP，所有后端）
    echo("🔧 [3] 清理 iptables 规则（TCPMSS + DSCP + INVALID DROP）...")
    ipt_clear(V4_CMDS + V6_CMDS, PAT_OWN_MANGLE)
    for cmd in V4_CMDS:
        if not have_cmd(cmd):
            continue
        for chain in ("INPUT", "OUTPUT"):
            run([cmd, "-w", "2", "-t", "filter", "-D", chain, "-m", "conntrack",
                 "--ctstate", "INVALID", "-j", "DROP"], timeout=5)
    echo("  ✅ 已清理所有后端的 TCPMSS/DSCP/INVALID DROP 规则")
    # 同步剥掉 netfilter-persistent 保存文件里的 mangle 段并重新保存，
    # 否则下次开机会把 TCPMSS/DSCP 又恢复回来（nat 表端口跳跃规则不受影响）
    for pf in strip_persistent_mangle():
        echo(f"  ✅ 已从 {pf} 移除 mangle 段")
    if have_cmd("netfilter-persistent"):
        run(["netfilter-persistent", "save"], timeout=60)

    # [4] sysctl 配置（删除本脚本文件 + 恢复被禁用的冲突文件）
    echo("🔧 [4] 清理 sysctl 配置...")
    for f in (SYSCTL_AUTH_FILE, SYSCTL_OVERRIDE_FILE,
              "/etc/sysctl.d/98-net-optimize-mptcp.conf"):
        _rm(f)
    echo("  ✅ 已删除 sysctl 配置文件")
    # 老版本整份改名禁用过的文件：改回来（4.3.0 之前的装机才有）
    for f in sorted(glob.glob("/etc/sysctl.d/*.disabled-by-net-optimize-*")):
        orig = re.sub(r"\.disabled-by-net-optimize-.*$", "", f)
        if not os.path.isfile(orig):
            os.rename(f, orig)
            echo(f"  ✅ 已恢复（老版整份禁用的）: {orig}")
        else:
            _rm(f)
            echo(f"  🗑 已删除残留: {f}")
    # 【4.3.0 起是逐行注释，所以这里也要逐行还原】只还原带我们标记的那几行，
    # 别人自己注释掉的不碰。/etc/sysctl.d 和 /etc/sysctl.conf 同一套处理。
    for f in sorted(glob.glob("/etc/sysctl.d/*.conf")) + ["/etc/sysctl.conf"]:
        if not os.path.isfile(f) or f in (SYSCTL_AUTH_FILE, SYSCTL_OVERRIDE_FILE):
            continue
        content = read_text(f)
        restored = content.replace(DISABLED_MARK, "")
        if restored != content:
            write_text(f, restored)
            echo(f"  ✅ 已还原被注释的冲突项: {f}")
    run(["sysctl", "--system"], timeout=60)
    echo("  ✅ sysctl 已重新加载")

    # [5] ulimit
    echo("🔧 [5] 清理 ulimit 配置...")
    _rm("/etc/security/limits.d/99-net-optimize.conf")
    sysconf = read_text("/etc/systemd/system.conf")
    restored = re.sub(r"^DefaultLimitNOFILE.*\n?", "", sysconf, flags=re.M)
    if restored != sysconf:
        write_text("/etc/systemd/system.conf", restored)
    run(["systemctl", "daemon-reload"], timeout=30)
    echo("  ✅ 已清理 ulimit 配置")

    # [6] conntrack
    echo("🔧 [6] 清理 conntrack 配置...")
    _rm(CONNTRACK_MODULES_CONF)
    # 老装机的通用名那份：确认是本模块写的才删 —— 无条件删会误伤别人的同名文件
    if "Net-Optimize" in read_text(CONNTRACK_MODULES_CONF_OLD):
        _rm(CONNTRACK_MODULES_CONF_OLD)
    _rm("/etc/modprobe.d/net-optimize-conntrack.conf")
    _rm(QDISC_MODULES_CONF)
    echo("  ✅ 已删除 conntrack / 队列模块开机加载、hashsize 配置")

    # [7] NIC offload / RPS/RFS / CPU 调频 / initcwnd 钩子持久化
    echo("🔧 [7] 清理网卡/CPU 持久化配置...")
    for f in ("/etc/udev/rules.d/99-net-optimize-offload.rules",
              "/etc/tmpfiles.d/net-optimize-rps.conf",
              "/etc/tmpfiles.d/net-optimize-cpufreq.conf",
              "/etc/networkd-dispatcher/routable.d/50-initcwnd"):
        _rm(f)
    echo("  ✅ 已删除 offload/RPS/RFS/cpufreq/initcwnd-hook 持久化规则")

    # [8] initcwnd 路由参数
    echo("🔧 [8] 清理 initcwnd 路由参数...")
    for fam, args in (("IPv4", ["ip", "-4"]), ("IPv6", ["ip", "-6"])):
        gw = run(args + ["route", "show", "default"], timeout=5).stdout
        line = gw.splitlines()[0] if gw.strip() else ""
        if line and "initcwnd" in line:
            parts = shlex.split(strip_route_params(line))
            run(args + ["route", "change"] + parts, timeout=5)
            echo(f"  ✅ 已清除 {fam} initcwnd")

    # [9] Nginx 自动更新 cron（nginx 本体与源保留，不影响正在用的网站/证书）+ 脚本月度自更新 cron
    echo("🔧 [9] 清理 Nginx 自动更新 cron...")
    _rm(NGINX_CRON)
    _rm(SELFUPD_CRON)
    echo("  ✅ 已删除 Nginx 自动更新 cron")
    if jobq_cleanup_if_unused():     # 凌晨任务排队器：没有别的定时任务在用了才撤（代理主体可能还在用）
        echo("  ✅ 已删除凌晨任务排队器（没有别的任务在用）")

    # [10] 配置目录 + 脚本本体（含旧版 bash 遗留文件）
    echo("🔧 [10] 删除脚本和配置...")
    shutil.rmtree(CONFIG_DIR, ignore_errors=True)
    shutil.rmtree("/etc/net-optimize-backup", ignore_errors=True)
    for f in (SCRIPT_PATH, "/usr/local/sbin/net-optimize-nginx-upgrade") + LEGACY_BASH:
        _rm(f)
    echo("  ✅ 已删除 /etc/net-optimize 与脚本本体（含旧版 bash 遗留）")

    # [11] 临时 swap 残留（正常运行结束会自动清，异常中断可能留下）
    #      新版落 /var，旧版落 /tmp —— 两处都清，免得老机器留着旧残留。
    for swap_file in ("/var/.net-optimize-swap", "/tmp/.net-optimize-swap"):
        if os.path.exists(swap_file):
            run(["swapoff", swap_file], timeout=30)
            _rm(swap_file)
            echo("  ✅ 已清理临时 swap 残留")

    echo("")
    echo("=" * 60)
    echo("🎉 所有 Net-Optimize 配置已清除，系统已恢复默认状态")
    echo("📌 建议重启一次，让内核参数完全回到系统默认：reboot")
    echo("📌 重启后可验证：sysctl net.ipv4.tcp_congestion_control / "
         "iptables -t mangle -L -n -v")


# === 主流程 ===
def main_optimize(argv):
    require_root()
    ensure_swap()

    echo(f"🚀 Net-Optimize-Ultimate v{VERSION} 开始执行...")
    echo("========================================================")

    auto_update(argv)   # 自动更新（SHA256SUMS 校验通过才替换并 exec 新版本）
    self_install()      # python3 <(curl ...) 时 /dev/fd 无法回读，允许失败

    clean_old_config()
    clean_legacy_bash()
    maybe_install_tools()
    setup_ulimit()
    setup_tcp_congestion()
    write_sysctl_conf()
    converge_sysctl_authority()
    force_apply_sysctl_runtime()
    setup_conntrack()
    setup_nic_offload()
    setup_rps_rfs()
    setup_cpu_governor()
    setup_mss_clamping()
    _remember_reserved()        # 保留端口按哪版节点画像算的（config 刚被 setup_mss_clamping 整份重写过）
    clear_dscp_residue()        # DSCP 4.5.17 起不再打；clean_old_config 没触发时（新机器）也兜一下
    setup_initcwnd()
    setup_aggressive_tc()
    setup_game_qos()
    setup_adaptive_qos()
    fix_nginx_repo()
    install_boot_service()

    print_status()

    echo("✅ 所有优化配置完成！")
    echo("")
    echo("📌 重要提示：")
    echo("  1. 缓冲区大小已按内存自动计算，重启后完全生效")
    echo("  2. 检查状态: systemctl status net-optimize")
    echo("  3. 查看连接: cat /proc/net/nf_conntrack | head -20")
    echo("  4. 验证MSS: iptables -t mangle -L -n -v")
    echo("  5. 查看 CPU 调频: cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor")
    echo(f"  6. 完整检测: python3 {SCRIPT_PATH} --check")
    echo("")

    ask_reboot()


def ask_reboot():
    """跑完问要不要立即重启（默认否）。跑的那几分钟里误碰进去的键先丢掉、混进回答的按键码去掉（见 _clean_answer）：
       10/26 DMIT 那台跑的时候碰了 Home 键（屏上那个 ^[[H），最后打 y 回车，读到的是「ESC[Hy」，没重启；
       反过来跑的时候早按了 y 回车，问的时候只敲回车，老代码直接重启了——重启会断开所有连接，必须是问了以后答的 y。

       例外：NETOPT_AUTO_REBOOT=1（xy-installer 菜单档位转后台跑时传）——用户在菜单
       确认那步已经答过 y、且提示里写明跑完自动重启整机，不再二次确认；后台没有终端
       也问不了，断线了照样重启（仓库主人 2026-12-14 确认）。"""
    if os.environ.get("NETOPT_AUTO_REBOOT") == "1":
        echo("🌀 优化完成，按菜单确认时说好的自动重启整机（3 秒后）...")
        time.sleep(3)
        run(["reboot"], timeout=10)
        return
    if not sys.stdin.isatty():
        echo("📌 非交互模式，请手动重启以应用优化")
        return
    _flush_typeahead(sys.stdin)
    try:
        answer = _clean_answer(input("🔄 是否立即重启以生效所有优化？(y/N): "))
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if answer.lower() in ("y", "yes"):
        echo("🌀 系统将在3秒后重启...")
        time.sleep(3)
        run(["reboot"], timeout=10)
    else:
        echo("📌 请稍后手动重启以应用所有优化")


# === 换 BBRv3 内核（XanMod，--xanmod）===
# 主线内核到 7.x 还是 BBRv1；XanMod 自带 Google 的 BBRv3（名字仍叫 bbr，默认就开）。
# 仓库主人 10/11 点头加的。流程：查能不能换 → 问一次（默认否）→ 配源、装包 →
# 把我们 sysctl 文件里的拥塞算法对成 bbr → 问要不要现在重启（默认否）。
#
# 【出网】dl.xanmod.org 拿签名公钥（https）；deb.xanmod.org 拿包，先试 https，不通再退回官方写法 http。
#   对方能看到这台 VPS 的 IP（跟 nginx 官方源一样）；走 http 时路上看得出装的是 XanMod 内核，包有签名改不了。
# 【选包】MAIN 优先、没有再 LTS：GRUB 默认引导版本最高的内核，MAIN 最新才稳压原厂内核；
#   Debian 12 只有 LTS；CPU 只到 x86-64-v1 的也只有 LTS；v4 的 CPU 用 v3 包（XanMod 不出 v4）。
# 【不碰】不自动重启（会断开正在看的片和所有连接）；不删原厂内核（起不来时在 GRUB 里选回它）。
XANMOD_KEY_URL = "https://dl.xanmod.org/archive.key"
XANMOD_HOST = "deb.xanmod.org"
XANMOD_LIST = "/etc/apt/sources.list.d/xanmod-release.list"
XANMOD_KEYRING = "/etc/apt/keyrings/xanmod-archive-keyring.gpg"
APT_SOURCES_DIR = "/etc/apt/sources.list.d"
APT_SOURCES_MAIN = "/etc/apt/sources.list"
CPUINFO = "/proc/cpuinfo"
BOOT_DIR = "/boot"
EFI_VARS = "/sys/firmware/efi/efivars"
OLD_CODENAMES = {"stretch", "buster", "bullseye", "xenial", "bionic", "focal", "jammy"}
APT_LOCK_WAIT = "DPkg::Lock::Timeout=300"   # 新机开机那会儿 unattended-upgrades 常占着锁：等它，别当成源连不上


def _uname():
    return os.uname()


# 混进回答里的按键码：手机终端误碰 Home / 方向键会把 ESC[H、ESC[A 这类序列塞进这一行（屏上显示成 ^[[H），
# 跟打的 y 连在一起就认不出来了。CSI（ESC [ … 字母）、SS3（ESC O x）、ESC 加一个字符，再加其余控制字符。
_KEYCODES = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|O.|.)|[\x00-\x1f\x7f]")


def _clean_answer(s):
    return _KEYCODES.sub("", s or "").strip()


def _flush_typeahead(f):
    """问要紧的事（重启、换内核）之前，把之前误碰进去还没读走的键丢掉——早按的 y 回车不能替人答。"""
    try:
        termios.tcflush(f, termios.TCIFLUSH)
    except (termios.error, OSError, ValueError, AttributeError):
        pass


def _ask_tty(prompt):
    """读一行回答：优先 /dev/tty（curl | python3 管道下 stdin 不是终端）；都读不到当回车（= 默认）。
       这里问的都是换内核、重启这种要紧事：先丢掉之前误碰进去的键，再去掉混进来的按键码。"""
    try:
        with open("/dev/tty") as t:
            _flush_typeahead(t)
            print(prompt, end="", flush=True)
            return _clean_answer(t.readline())
    except OSError:
        pass
    try:
        return _clean_answer(input(prompt))
    except (OSError, EOFError):
        return ""


def cloud_vendor():
    """认大云厂商：谷歌云 / AWS / Azure / 甲骨文用自家专用内核（网卡、硬盘驱动在里面），换通用内核最容易开不了机。
    先读 DMI（云厂商虚拟主板自己写的），再看内核名后缀（Ubuntu 云镜像 -gcp / -aws / -azure / -oracle；
    甲骨文 DMI 写的是 QEMU，只能靠这个）。只读本机文件，不出网。
    DMIT、搬瓦工这类普通 KVM 小鸡是通用内核，认不出 = 返回空，不吓人。"""
    v = (read_text("/sys/class/dmi/id/sys_vendor") + " " + read_text("/sys/class/dmi/id/product_name")).lower()
    for key, name in (("google", "谷歌云"), ("amazon", "AWS"), ("microsoft", "Azure / Hyper-V")):
        if key in v:
            return name
    rel = _uname().release.lower()
    for suf, name in (("-gcp", "谷歌云"), ("-aws", "AWS"), ("-azure", "Azure"), ("-oracle", "甲骨文云")):
        if rel.endswith(suf):
            return name
    return ""


def _tip(text):
    _color("1;33", f"  提示：{text}")


def cpu_x86_level():
    """x86-64 psABI 档位 1~4，跟 XanMod 的 check_x86-64_psabi.sh 查同一套 flag；读不到返回 0。"""
    m = re.search(r"^flags\s*:\s*(.*)$", read_text(CPUINFO), re.M)
    if not m:
        return 0
    have, level = set(m.group(1).split()), 0
    for need in ({"lm", "cmov", "cx8", "fpu", "fxsr", "mmx", "syscall", "sse2"},
                 {"cx16", "lahf_lm", "popcnt", "sse4_1", "sse4_2", "ssse3"},
                 {"avx", "avx2", "bmi1", "bmi2", "f16c", "fma", "abm", "movbe", "xsave"},
                 {"avx512f", "avx512bw", "avx512cd", "avx512dq", "avx512vl"}):
        if not need <= have:
            break
        level += 1
    return level


def xanmod_pkgs(level):
    """按 CPU 档位给候选包，MAIN 在前（见上面【选包】）。装错档位开不了机。"""
    if level >= 3:
        return ["linux-xanmod-x64v3", "linux-xanmod-lts-x64v3"]
    if level == 2:
        return ["linux-xanmod-x64v2", "linux-xanmod-lts-x64v2"]
    return ["linux-xanmod-lts-x64v1"] if level == 1 else []


def container_kind():
    """在容器里返回类型（lxc / openvz / docker …），不在返回空。容器跟宿主机共用内核，换不了。"""
    r = run(["systemd-detect-virt", "--container"], timeout=5)
    v = r.stdout.strip()
    if r.returncode == 0 and v and v != "none":
        return v
    if os.path.isdir("/proc/vz") and not os.path.isdir("/proc/bc"):
        return "openvz"
    for p, kind in (("/.dockerenv", "docker"), ("/run/.containerenv", "podman")):
        if os.path.exists(p):
            return kind
    return ""


def secure_boot_on():
    """UEFI Secure Boot 开着：XanMod 内核没签名，开机会被拒。efivar 前 4 字节是属性，第 5 字节 1 = 开。"""
    for p in glob.glob(f"{EFI_VARS}/SecureBoot-*"):
        try:
            with open(p, "rb") as f:
                b = f.read()
        except OSError:
            continue
        if len(b) >= 5 and b[4] == 1:
            return True
    return False


def _kver(v):
    """6.18.55-x64v3-xanmod1 → (6, 18, 55)，比谁新用（GRUB 默认引导版本最高的）。"""
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


def _boot_kernels():
    """/boot 里装着的内核版本（去掉 vmlinuz- 前缀）。"""
    return [os.path.basename(p)[len("vmlinuz-"):] for p in glob.glob(f"{BOOT_DIR}/vmlinuz-*")]


def _free_mb(path):
    try:
        return shutil.disk_usage(path).free // (1 << 20)
    except OSError:
        return 0


def _apt_need_mb(out):
    """apt-get install --assume-no 输出里「要下载 + 装完多占」合计（MB）；看不出来返回 None。"""
    unit = {"B": 1 / 1048576, "kB": 1 / 1024, "MB": 1, "GB": 1024}
    total, hit = 0.0, False
    for pat in (r"Need to get ([\d.,]+) ([kMG]?B)",
                r"After this operation, ([\d.,]+) ([kMG]?B) of additional"):
        m = re.search(pat, out)
        if m:
            total += float(m.group(1).replace(",", "")) * unit[m.group(2)]
            hit = True
    return int(total) + 1 if hit else None


def _dearmor(data):
    """签名公钥 → apt 认的二进制 keyring（等于 gpg --dearmor），省得为这一步装 gnupg。不像公钥返回 None。"""
    if data and data[0] & 0x80:                     # 本来就是二进制
        return data
    try:
        txt = data.decode("ascii")
    except (UnicodeDecodeError, AttributeError):
        return None
    m = re.search(r"-----BEGIN PGP PUBLIC KEY BLOCK-----\r?\n(.*?)\r?\n-----END PGP PUBLIC KEY BLOCK-----",
                  txt, re.S)
    if not m:
        return None
    body = m.group(1).replace("\r", "").split("\n")
    if "" in body:                                   # 头部（Version: / Comment:）到第一个空行为止
        body = body[body.index("") + 1:]
    b64 = "".join(ln.strip() for ln in body if ln.strip() and not ln.startswith("="))   # = 开头那行是校验和
    try:
        raw = base64.b64decode(b64, validate=True)
    except ValueError:
        return None
    return raw if raw and raw[0] & 0x80 else None


def _xanmod_other_sources():
    """别的源文件里已经配着 deb.xanmod.org（手动装过）：再加一份 apt 会报 Signed-By 冲突、整个 update 失败。"""
    files = [APT_SOURCES_MAIN] + sorted(glob.glob(f"{APT_SOURCES_DIR}/*.list")
                                        + glob.glob(f"{APT_SOURCES_DIR}/*.sources"))
    return [f for f in files if f != XANMOD_LIST and any(
        XANMOD_HOST in ln and not ln.lstrip().startswith("#") for ln in read_text(f).splitlines())]


def _apt_update_only(listfile):
    """只更新这一个源：试 https / http 通不通、有没有这个系统的包，别的源坏了也不受牵连。
       连不上时 apt-get update 只给 W: 警告、退出码照样是 0（实测 apt 2.7），所以看输出：有 Get/Hit、没有 Err。"""
    r = run(["apt-get", "-o", APT_LOCK_WAIT, "update", "-o", f"Dir::Etc::sourcelist={listfile}",
             "-o", "Dir::Etc::sourceparts=-", "-o", "APT::Get::List-Cleanup=0"], timeout=300,
            env_extra={"DEBIAN_FRONTEND": "noninteractive", "LC_ALL": "C"})
    out = (r.stdout or "") + (r.stderr or "")
    return (r.returncode == 0 and re.search(r"^(Get|Hit):", out, re.M) is not None
            and re.search(r"^Err:|Failed to fetch", out, re.M) is None)


def _apt_candidate(pkg):
    out = run(["apt-cache", "policy", pkg], timeout=60, env_extra={"LC_ALL": "C"}).stdout
    m = re.search(r"Candidate:\s*(\S+)", out)
    return m.group(1) if m and m.group(1) != "(none)" else ""


def _xanmod_fix_cc():
    """我们 sysctl 文件里的拥塞算法不是 bbr 系（4.5.4 及以前在原厂内核上会写成 cubic）就改成 bbr，
       不然换了内核重启还是被它压回 cubic。没跑过网络优化（没这两个文件）不用管：XanMod 默认就是 bbr。"""
    for f in (SYSCTL_AUTH_FILE, SYSCTL_OVERRIDE_FILE):
        s = read_text(f)
        n = re.sub(r"^(\s*net\.ipv4\.tcp_congestion_control\s*=\s*)(?!bbr)\S+[ \t]*$", r"\1bbr", s, flags=re.M)
        if s and n != s:
            write_text(f, n, mode=SYSCTL_AUTH_MODE if f == SYSCTL_AUTH_FILE else 0o644)


def xanmod_precheck():
    """能换返回 ("", 候选包, codename)；换不了返回 (原因, [], "")。只读，什么都不改。"""
    machine = _uname().machine
    if machine != "x86_64":
        return f"只支持 x86_64（这台是 {machine}）", [], ""
    kind = container_kind()
    if kind:
        return f"容器（{kind}）跟宿主机共用内核", [], ""
    if not have_cmd("apt-get"):
        return "只支持 Debian / Ubuntu", [], ""
    distro, codename = detect_distro()
    if distro not in ("debian", "ubuntu") or codename == "unknown":
        return "只支持 Debian 12+ / Ubuntu 24.04+", [], ""
    if codename in OLD_CODENAMES:
        return f"系统太老（{codename}），要 Debian 12+ / Ubuntu 24.04+", [], ""
    if secure_boot_on():
        return "开着 Secure Boot，XanMod 内核没签名开不了机", [], ""
    pkgs = xanmod_pkgs(cpu_x86_level())
    if not pkgs:
        return "读不到 CPU 指令集", [], ""
    return "", pkgs, codename


def _xanmod_finish(what, assume_yes):
    """装好之后的那一行：GRUB 默认引导版本最高的内核，原厂的更新就说清楚、不问重启。"""
    top = max(_boot_kernels(), key=lambda k: (_kver(k), "xanmod" in k))   # 同版本号时 GRUB 也排 XanMod 在前
    if "xanmod" not in top:
        yellow(f"  ⚠ {what}，但开机默认还是 {top}（比 XanMod 新）；重启时在 GRUB 里手动选 XanMod")
        return
    green(f"  ✔ {what}，重启后生效")
    _xanmod_reboot_prompt(assume_yes)


def _xanmod_reboot_prompt(assume_yes):
    _tip("重启会断开所有连接，正在看的片也会断")
    if assume_yes:          # --yes 只免掉安装那一问；重启从不替人做
        return
    if _ask_tty("  现在重启？[y/N]: ").lower() in ("y", "yes"):
        run(["systemctl", "reboot"], timeout=10)


def cmd_xanmod(assume_yes=False):
    """菜单 12 → 4「换 BBRv3 内核（XanMod）」。每种结果屏上一行 ✔ / ⚠。"""
    cc_key = "net.ipv4.tcp_congestion_control"
    rel = _uname().release
    done = sorted((k for k in _boot_kernels() if "xanmod" in k), key=_kver)
    if "xanmod" in rel or read_text(BBR_VERSION_FILE).strip() == "3":   # 别家 BBRv3 内核也算，不再装 XanMod
        _xanmod_fix_cc()                       # 已经在跑：顺手把拥塞算法对上（装了 v3 却跑着 cubic 就是这样）
        if not get_sysctl(cc_key).startswith("bbr"):
            set_sysctl(cc_key, "bbr")
        green(f"  ✔ 已经换好了（{rel}），拥塞算法：{cc_label(get_sysctl(cc_key))}")
        if done and not assume_yes:
            _xanmod_menu()
        return
    if done:
        _xanmod_fix_cc()
        if not assume_yes:
            echo(f"  XanMod 内核已装好（{done[-1]}），还没重启换上")
            return _xanmod_menu()
        return _xanmod_finish(f"XanMod 内核已装好（{done[-1]}）", assume_yes)

    why, pkgs, codename = xanmod_precheck()
    if why:
        yellow(f"  ⚠ 这台换不了：{why}")
        return
    echo(f"  换 BBRv3 内核：XanMod · CPU x86-64-v{cpu_x86_level()} · {codename}")
    # 仓库主人 10/16：谷歌云一台换完直接起不来、重启也没用、SSH 连不上 —— 大云厂商用自家专用内核
    # （网卡 / 硬盘驱动在里面），换通用内核最容易出事 → 红色警告，输入 yes 才装。
    # 同日补充：DMIT 这类普通商用小鸡别爆红，免得把人吓得不敢装 → 认不出大云的照旧一行提示 + [y/N]。
    vendor = cloud_vendor()
    if vendor:
        _color("1;31", f"  ⚠ 这台是{vendor}，自带专用内核，换了很可能开不了机、SSH 连不上，只能后台 VNC 救或重装")
        ok = assume_yes or _ask_tty("  确认换就输入 yes（其他一律取消）: ").strip().lower() == "yes"
    else:
        _tip("要重启才生效；万一起不来，用服务商后台 VNC 在 GRUB 里选回原来的内核")
        ok = assume_yes or _ask_tty("  确认换？[y/N]: ").strip().lower() in ("y", "yes")
    if not ok:
        echo("  已取消，什么都没改")
        return

    # ① 软件源：别处手动配过就用它的；没有就加我们的（先 https 后 http）
    added = False
    others = _xanmod_other_sources()
    if not others:
        key = _dearmor(fetch_url(XANMOD_KEY_URL, timeout=20) or b"")
        if not key:
            yellow("  ⚠ 拿不到 XanMod 的签名公钥（dl.xanmod.org 连不上），什么都没改")
            return
        os.makedirs(os.path.dirname(XANMOD_KEYRING), exist_ok=True)
        with open(XANMOD_KEYRING, "wb") as f:
            f.write(key)
        os.chmod(XANMOD_KEYRING, 0o644)
        added = True
        for scheme in ("https", "http"):
            write_text(XANMOD_LIST, "# Net-Optimize: XanMod kernel (BBRv3)\n"
                       f"deb [signed-by={XANMOD_KEYRING}] {scheme}://{XANMOD_HOST} {codename} main\n")
            if _apt_update_only(XANMOD_LIST):
                break
        else:
            _rm(XANMOD_LIST); _rm(XANMOD_KEYRING)
            yellow(f"  ⚠ 连不上 XanMod 软件源，或它没有 {codename} 的包；已撤掉刚加的源")
            return

    def undo(msg):
        if added:                               # apt 只读还配着的源的列表，撤掉就不会再被用到
            _rm(XANMOD_LIST); _rm(XANMOD_KEYRING)
            msg += "；已撤掉刚加的源"
        yellow(f"  ⚠ {msg}")

    # ② 全量 update（依赖可能在系统源里），挑有货的包，算空间
    check_dpkg_clean()
    apt(["-o", APT_LOCK_WAIT, "update"], timeout=600)
    pkg = next((p for p in pkgs if _apt_candidate(p)), "")
    if not pkg:
        return undo(f"XanMod 源里没有 {' / '.join(pkgs)}")
    r = run(["apt-get", "install", "--assume-no", "--no-install-recommends", pkg], timeout=120,
            env_extra={"LC_ALL": "C", "DEBIAN_FRONTEND": "noninteractive"})
    need = _apt_need_mb(r.stdout + r.stderr) or 1024
    root_free = _free_mb("/")
    if root_free < need + 200:
        return undo(f"磁盘不够：要 {need + 200} MB，/ 只剩 {root_free} MB")
    if os.path.ismount(BOOT_DIR) and _free_mb(BOOT_DIR) < 150:
        return undo(f"/boot 只剩 {_free_mb(BOOT_DIR)} MB（要 150 MB）")

    # ③ 装（几分钟；apt 输出不上屏，出错只报最后一行）
    echo(f"  下载安装 {pkg}（几分钟，别关窗口）…")
    # 依赖可能顺带升级 libc / libssl，needrestart 会接着重启用到它们的服务（sing-box / nginx …），
    # 正在看的片就断了（CLAUDE.md 第六节）。这里让它歇着：只装内核，服务等重启时一起换。
    r = run(["apt-get", "-o", APT_LOCK_WAIT, "install", "-y", "--no-install-recommends", pkg], timeout=1800,
            env_extra={"DEBIAN_FRONTEND": "noninteractive", "NEEDRESTART_SUSPEND": "1", "NEEDRESTART_MODE": "l"})
    ks = sorted((k for k in _boot_kernels() if "xanmod" in k), key=_kver)
    if r.returncode != 0 or not ks:
        last = next((ln for ln in reversed((r.stderr or r.stdout).strip().splitlines()) if ln.strip()), "")
        yellow(f"  ⚠ 没装上{('：' + last.strip()) if last else ''}；再选一次本项重试")
        return
    _xanmod_fix_cc()
    _xanmod_finish(f"装好了：{pkg}（{ks[-1]}）", assume_yes)


# === 装好以后：更新 / 卸载（仓库主人 10/30：「bbr v3里面要不要做几个按钮…不过卸载一定要输yes」）===
# 平时不自动升：升内核要重启，自动重启会断开正在看的片（CLAUDE.md 第六节）。在这里手动点，重启照样问、默认否。
def _xanmod_installed_pkgs():
    """装着的 XanMod 包（元包 linux-xanmod-* 和带 xanmod 的 linux-image / linux-headers）。"""
    out = run(["dpkg-query", "-W", "-f", "${Package} ${db:Status-Abbrev}\n"], timeout=60,
              env_extra={"LC_ALL": "C"}).stdout
    pk = []
    for ln in out.splitlines():
        parts = ln.split()
        if len(parts) >= 2 and parts[1][:2] == "ii" and "xanmod" in parts[0]:
            pk.append(parts[0])
    return pk


def _xanmod_menu():
    echo("  1. 更新 BBRv3 内核")
    echo("  2. 卸载 BBRv3，回到系统内核")
    echo("  0. 返回")
    c = _ask_tty("  选择: ")
    if c == "1":
        xanmod_update()
    elif c == "2":
        xanmod_remove()


def xanmod_update():
    """更新到 XanMod 源里的最新版：只升装着的那几个 xanmod 包，别的包不动；有新内核才问重启。"""
    pk = [p for p in _xanmod_installed_pkgs() if p.startswith("linux-xanmod")] or _xanmod_installed_pkgs()
    if not pk:
        yellow("  ⚠ 没找到装着的 XanMod 包，没法更新")
        return
    check_dpkg_clean()
    echo("  检查更新（几分钟，别关窗口）…")
    before = set(_boot_kernels())
    apt(["-o", APT_LOCK_WAIT, "update"], timeout=600)
    # needrestart 歇着：依赖顺带升了 libc / libssl 也不重启 sing-box / nginx（同安装那段）
    r = run(["apt-get", "-o", APT_LOCK_WAIT, "install", "-y", "--only-upgrade", "--no-install-recommends"] + pk,
            timeout=1800, env_extra={"DEBIAN_FRONTEND": "noninteractive", "NEEDRESTART_SUSPEND": "1",
                                     "NEEDRESTART_MODE": "l"})
    if r.returncode != 0:
        last = next((ln for ln in reversed((r.stderr or r.stdout).strip().splitlines()) if ln.strip()), "")
        yellow(f"  ⚠ 没更新成{('：' + last.strip()) if last else ''}；再选一次重试")
        return
    new = sorted((k for k in set(_boot_kernels()) - before if "xanmod" in k), key=_kver)
    if not new:
        cur = sorted((k for k in _boot_kernels() if "xanmod" in k), key=_kver)
        green(f"  ✔ 已经是最新（{cur[-1] if cur else _uname().release}）")
        return
    _xanmod_finish(f"更新到 {new[-1]}", False)


def xanmod_remove(assume_yes=False):
    """卸载 XanMod、回到系统内核。没有别的内核可回就不卸（卸了开不了机）。要输 yes。
       assume_yes：节点面板 20 → 5「全部卸载」调（--xanmod-remove --yes，那边已经输过 yes），不再问、也不问重启
       （那边全卸完统一问一次）。卸成了返回 True。"""
    stock = sorted((k for k in _boot_kernels() if "xanmod" not in k), key=_kver)
    if not stock:
        yellow("  ⚠ /boot 里没有系统内核可回，卸了就开不了机，没卸")
        return False
    pk = _xanmod_installed_pkgs()
    if not pk:
        yellow("  ⚠ 没找到装着的 XanMod 包")
        return False
    if not assume_yes:
        _color("1;31", f"  ⚠ 卸载后回到系统内核（{stock[-1]}），BBRv3 换回 BBRv1，要重启才生效；系统内核起不来只能后台 VNC 救")
        if _ask_tty("  确认卸载就输入 yes（其他一律取消）: ").strip().lower() != "yes":
            echo("  已取消，什么都没改")
            return False
    check_dpkg_clean()
    # 卸正在跑的内核时，Debian / Ubuntu 的内核包会用 debconf 问「真要删正在用的内核？」，没人答默认中止 → 先答好
    run(["debconf-set-selections"], timeout=30,
        text_input="linux-base linux-base/removing-running-kernel boolean false\n")
    r = run(["apt-get", "-o", APT_LOCK_WAIT, "purge", "-y"] + pk, timeout=1800,
            env_extra={"DEBIAN_FRONTEND": "noninteractive", "NEEDRESTART_SUSPEND": "1", "NEEDRESTART_MODE": "l"})
    left = [k for k in _boot_kernels() if "xanmod" in k]
    if r.returncode != 0 or left:
        last = next((ln for ln in reversed((r.stderr or r.stdout).strip().splitlines()) if ln.strip()), "")
        yellow(f"  ⚠ 没卸干净{('：' + last.strip()) if last else ''}；再选一次重试")
        return False
    if have_cmd("update-grub"):
        run(["update-grub"], timeout=300)
    if not _xanmod_other_sources():              # 我们加的源一起撤（别处手动配的不碰）
        _rm(XANMOD_LIST); _rm(XANMOD_KEYRING)
    green(f"  ✔ 已卸载，重启后回到系统内核（{stock[-1]}）")
    if not assume_yes:
        _xanmod_reboot_prompt(False)
    return True


# === 状态检测（--check，原 net-optimize-check.sh v1.11 完整移植）===
def _color(code, msg):
    print(f"\033[{code}m{msg}\033[0m", flush=True)


def green(msg):
    _color("32", msg)


def yellow(msg):
    _color("33", msg)


def red(msg):
    _color("31", msg)


def c_title():
    echo("=" * 60)


def c_sep():
    echo("-" * 60)


def svc_state(unit, want_on=True):
    """want_on=False：按设置就该关着（自适应切换默认关），关着是正常的，不标黄；该关却在跑才标黄。"""
    if run(["systemctl", "cat", unit], timeout=5).returncode != 0:
        echo(f"  - {unit}: (not installed)")
        return
    en = run(["systemctl", "is-enabled", unit], timeout=5).stdout.strip()
    act = run(["systemctl", "is-active", unit], timeout=5).stdout.strip()
    if not want_on:
        if act == "active":
            yellow(f"  - {unit}: enabled={en}, active={act}（设置是关，却在跑）")
        else:
            echo(f"  - {unit}: 关（按设置，菜单 12 → 7 可开）")
        return
    (green if act == "active" else yellow)(f"  - {unit}: enabled={en}, active={act}")


def check_ipt_backend():
    """检测版后端探测：优先返回已有 TCPMSS 规则的后端（只读，不试写）。"""
    for cmd in V4_CMDS:
        if have_cmd(cmd) and ipt_count(cmd, PAT_TCPMSS) > 0:
            return cmd
    if have_cmd("iptables"):
        r = run(["iptables", "-t", "mangle", "-S", "POSTROUTING"], timeout=5)
        if re.search(r"iptables-legacy", (r.stdout or "") + (r.stderr or ""), re.I) \
                and have_cmd("iptables-legacy"):
            return "iptables-legacy"
        return "iptables"
    if have_cmd("iptables-legacy"):
        return "iptables-legacy"
    if have_cmd("iptables-nft"):
        return "iptables-nft"
    return ""


def ethtool_features(iface):
    out = run(["ethtool", "-k", iface], timeout=5).stdout
    feats = {}
    for line in out.splitlines():
        m = re.match(r"^\s*([\w-]+):\s*(\S+)", line)
        if m:
            feats[m.group(1)] = m.group(2)
    return feats


def iface_root_qdisc(iface):
    out = run(["tc", "qdisc", "show", "dev", iface, "root"], timeout=5).stdout.split()
    return out[1] if len(out) > 1 else ""


def iface_qdiscs(iface):
    """出口网卡的根队列和直接挂在它下面的 → (根, [子…])。多队列网卡的根是 mq，它只是个总管，
       真干活的是每个发送队列下面挂的那个（default_qdisc=fq 时就是 fq）。ingress / clsact 不是它的子，不算。"""
    lines = [l.split() for l in run(["tc", "qdisc", "show", "dev", iface], timeout=5).stdout.splitlines()
             if l.startswith("qdisc ")]
    root = next((l for l in lines if len(l) > 3 and l[3] == "root"), None)
    if not root:
        return "", []
    h = root[2].rstrip(":")
    mine = ("", "0") if h == "0" else (h,)
    kids = [l[1] for l in lines if len(l) > 4 and l[3] == "parent" and l[4].split(":")[0] in mine]
    return root[1], kids


def iface_qdisc_label(iface):
    """屏上显示用：「fq」/「mq（每个队列 fq，共 2 个）」/「cake」。"""
    root, kids = iface_qdiscs(iface)
    if root == "mq" and kids:
        return f"mq（每个队列 {'/'.join(sorted(set(kids)))}，共 {len(kids)} 个）"
    return root


def _fq_fix():
    """出口不是 fq 时怎么办：容器（LXC / OpenVZ…）跟宿主机共用内核，队列改不了；内核没编进 fq 的
       说要换内核；其余的重跑一次就换上。"""
    kind = container_kind()
    if kind:
        return f"这是容器（{kind}），跟宿主机共用内核，队列改不了"
    if kernel_has("NET_SCH_FQ") == "n":
        return f"这台内核（{_uname().release}）没编进 fq，装模块没用，要用得换内核"
    return "再跑一次「12 网络优化」就换上"


def probe_path_mtu_quick():
    """检测版快速探测：-W1 仅打 1.1.1.1（与 check.sh 一致）。

    和 probe_path_mtu 一样要先挑一个支持 -M do 的 ping —— 否则在
    inetutils-ping 的机器上永远返回 0，体检会报"探测失败"而实际线路好得很。"""
    p = _ping_with_df()
    if not p:
        return _tracepath_mtu(("1.1.1.1",))
    for size in MSS_PROBE_SIZES:
        if run([p, "-c1", "-W1", "-M", "do", "-s", str(size), "1.1.1.1"],
               timeout=6).returncode == 0:
            return size + 28
    return 0


def cmd_check():
    cfg = config_read()
    ipt_cmd = check_ipt_backend()
    out_iface = detect_outbound_iface()

    echo(f"🔍 开始系统状态检测（Net-Optimize v{VERSION}）...")
    c_title()

    # === [1] 网络优化关键状态 ===
    echo("🌐 [1] 网络优化关键状态")
    c_sep()
    cc = get_sysctl("net.ipv4.tcp_congestion_control")
    qdisc = get_sysctl("net.core.default_qdisc")
    # 优先读取出口网卡实际 qdisc（多队列网卡带上每个队列挂的），无法获取时回退 sysctl 默认值
    iface_qdisc = iface_qdisc_label(out_iface) if out_iface and have_cmd("tc") else ""

    # 激进参数的标志值（netdev_max_backlog=1000000 只有激进档才写）；4.5.17 起激进档也用 fq
    aggressive = cfg.get("AGGRESSIVE_MODE", "") == "1" or \
        get_sysctl("net.core.netdev_max_backlog") == "1000000"
    if aggressive:
        green("⚡ 激进模式：已开启")
    if cc.startswith("bbr"):
        green(f"✅ 拥塞算法：{cc_label(cc)}")
    else:
        yellow(f"⚠️ 拥塞算法：{cc}（非 BBR 系列）")
        if kernel_has("TCP_CONG_BBR") == "n":
            yellow(f"  提示：这台内核（{_uname().release}）没编进 BBR，装模块没用，要用得换内核")
    if iface_qdisc:
        green(f"✅ 当前队列（{out_iface}）：{iface_qdisc}")
    else:
        green(f"✅ 默认队列：{qdisc}")
    if qdisc != "fq" and not Cfg.ENABLE_FQ_PIE:
        yellow(f"  提示：默认队列是 {qdisc}，新版默认 fq（BBR 标准搭档）——{_fq_fix()}")
    if has_sysctl_key("net.ipv4.tcp_mtu_probing"):
        green(f"✅ TCP MTU 探测：{get_sysctl('net.ipv4.tcp_mtu_probing')}")

    echo("✅ TCP 参数：")
    for k in ("tcp_window_scaling", "tcp_sack", "tcp_notsent_lowat",
              "tcp_no_metrics_save", "tcp_autocorking", "tcp_thin_linear_timeouts"):
        echo(f"   🔹 {k} = {get_sysctl('net.ipv4.' + k)}")

    echo("✅ 低延迟轮询：")
    bp, br = get_sysctl("net.core.busy_poll"), get_sysctl("net.core.busy_read")
    if bp.isdigit() and int(bp) > 0:
        green(f"   ✅ busy_poll={bp} μs busy_read={br} μs")
    else:
        echo(f"   🔹 busy_poll={bp} busy_read={br}（0=关闭）")

    echo("✅ UDP 缓冲：")
    for k in ("udp_rmem_min", "udp_wmem_min", "udp_mem"):
        echo(f"   🔹 {k} = {get_sysctl('net.ipv4.' + k)}")
    echo("✅ TCP 缓冲：")
    for k in ("tcp_rmem", "tcp_wmem", "tcp_mem"):
        echo(f"   🔹 {k} = {get_sysctl('net.ipv4.' + k)}")

    echo("✅ Core 缓冲（内存自适应）：")
    rmem_max = get_sysctl("net.core.rmem_max")
    echo(f"   🔹 系统内存: {meminfo_kb('MemTotal') // 1024} MB")
    echo(f"   🔹 rmem_default = {get_sysctl('net.core.rmem_default')}")
    echo(f"   🔹 wmem_default = {get_sysctl('net.core.wmem_default')}")
    if rmem_max.isdigit() and int(rmem_max) >= 134217728:
        green(f"   ✅ rmem_max = {rmem_max}（≥128MB）")
    else:
        echo(f"   🔹 rmem_max = {rmem_max}")
    echo(f"   🔹 wmem_max = {get_sysctl('net.core.wmem_max')}")
    echo(f"   🔹 netdev_max_backlog = {get_sysctl('net.core.netdev_max_backlog')}")
    echo("✅ 内存提交策略（应为 0 = 内核默认）：")
    _oc = get_sysctl("vm.overcommit_memory")
    echo(f"   🔹 vm.overcommit_memory = {_oc}  "
         f"vm.overcommit_ratio = {get_sysctl('vm.overcommit_ratio')}")
    if _oc == "2":
        yellow("   ⚠️ 严格提交记账(=2)：sing-box / xray / AdGuard / 容器这些 Go 程序会把虚拟内存顶满，")
        yellow("      小内存机 fork 不出新进程（Cannot allocate memory），严重时整台卡死。")
        yellow("      修复：sysctl -w vm.overcommit_memory=0（重跑本工具、重启都会自动改）")

    rp = get_sysctl("net.ipv4.conf.all.rp_filter")
    rp_msg = {"0": (yellow, "⚠️ rp_filter = 0（关闭）"),
              "1": (green, "✅ rp_filter = 1（严格）"),
              "2": (green, "✅ rp_filter = 2（松散，推荐）")}
    fn, msg = rp_msg.get(rp, (echo, f"ℹ️ rp_filter = {rp}"))
    fn(msg)
    check_reserved(cfg)

    # === [2] 网卡 Offload / RPS / RFS ===
    c_sep()
    echo("🔧 [2] 网卡 Offload / RPS / RFS")
    c_sep()
    if out_iface:
        echo(f"  出口网卡: {out_iface}")
        if have_cmd("ethtool"):
            feats = ethtool_features(out_iface)
            names = (("generic-receive-offload", "GRO"),
                     ("generic-segmentation-offload", "GSO"),
                     ("tcp-segmentation-offload", "TSO"),
                     ("scatter-gather", "SG"))
            offloads = " ".join(
                ("✅" if feats.get(f) == "on" else "❌") + s for f, s in names)
            echo(f"  Offload: {offloads}")

            lro = feats.get("large-receive-offload", "")
            if lro == "on":
                yellow("  ⚠️ LRO: on（开启转发时应关闭，重跑主脚本可修正）")
            else:
                echo(f"  🔹 LRO: {lro or '不支持'}（off 为正常）")

            ugro = feats.get("rx-udp-gro-forwarding", "")
            useg = feats.get("tx-udp-segmentation", "")
            if ugro == "on":
                green("  ✅ UDP GRO 转发: on（QUIC/Hysteria2/TUIC 加速）")
            else:
                echo(f"  🔹 UDP GRO 转发: {ugro or '不支持'}")
            if useg == "on":
                green("  ✅ UDP 发送分段卸载: on")
            else:
                echo(f"  🔹 UDP 发送分段卸载: {useg or '不支持'}")

        m = re.search(r"qlen (\d+)",
                      run(["ip", "link", "show", out_iface], timeout=5).stdout)
        if m:
            txql = int(m.group(1))
            if txql >= 10000:
                green(f"  ✅ txqueuelen: {txql}（激进）")
            else:
                echo(f"  🔹 txqueuelen: {txql}")

        rps_mask = ""
        for q in glob.glob(f"/sys/class/net/{out_iface}/queues/rx-*/rps_cpus"):
            rps_mask = read_text(q).strip()
            break
        if rps_mask and rps_mask.replace(",", "").strip("0"):
            green(f"  ✅ RPS 掩码: {rps_mask}")
        else:
            echo("  🔹 RPS: 未启用或单核")
        rfs = read_text("/proc/sys/net/core/rps_sock_flow_entries").strip()
        if rfs.isdigit() and int(rfs) > 0:
            green(f"  ✅ RFS: entries={rfs}")
        else:
            echo("  🔹 RFS: 未启用")
        if have_cmd("tc"):
            tcq = iface_qdisc_label(out_iface)
            if tcq:
                echo(f"  🔹 tc qdisc: {tcq}")

        xps_mask = ""
        for q in glob.glob(f"/sys/class/net/{out_iface}/queues/tx-*/xps_cpus"):
            xps_mask = read_text(q).strip()
            break
        if xps_mask and xps_mask.replace(",", "").strip("0"):
            green(f"  ✅ XPS 掩码: {xps_mask}")
        else:
            echo("  🔹 XPS: 未启用或单队列网卡")

        if have_cmd("ethtool"):
            coal = run(["ethtool", "-c", out_iface], timeout=5).stdout
            if coal.strip():
                m1 = re.search(r"Adaptive RX:\s*(\S+)", coal)
                m2 = re.search(r"^rx-usecs:\s*(\S+)", coal, re.M)
                arx = m1.group(1) if m1 else ""
                rxu = m2.group(1) if m2 else "?"
                if arx == "on":
                    green(f"  ✅ 中断合并: adaptive-rx on，rx-usecs={rxu}")
                else:
                    echo(f"  🔹 中断合并: adaptive-rx={arx or 'off'}，rx-usecs={rxu}")
            else:
                echo("  🔹 中断合并: 网卡不支持查询")

        r = run(["ip", "-o", "link", "show", "type", "wireguard"], timeout=5)
        wg_ifaces = [l.split(": ")[1].split("@")[0]
                     for l in r.stdout.splitlines() if ": " in l]
        if wg_ifaces:
            green(f"  ✅ WireGuard 接口: {' '.join(wg_ifaces)}")
            wg_gro = ethtool_features(wg_ifaces[0]).get("rx-udp-gro-forwarding", "")
            if wg_gro == "on":
                green(f"    ✅ WG 接口 UDP GRO 转发: on（{wg_ifaces[0]}）")
            else:
                echo(f"    🔹 WG 接口 UDP GRO 转发: {wg_gro or '不支持'}（{wg_ifaces[0]}）")
        else:
            echo("  🔹 WireGuard: 未检测到接口")

        if os.path.isfile("/etc/udev/rules.d/99-net-optimize-offload.rules"):
            green("  ✅ offload 持久化已配置")
        if os.path.isfile("/etc/tmpfiles.d/net-optimize-rps.conf"):
            green("  ✅ RPS/RFS/XPS 持久化已配置")
    else:
        yellow("  ⚠️ 无法检测出口网卡")

    # === [2b] CPU 调频 ===
    c_sep()
    echo("⚡ [2b] CPU 调频策略")
    c_sep()
    gov_files = glob.glob("/sys/devices/system/cpu/cpu*/cpufreq/scaling_governor")
    if gov_files:
        govs = [read_text(g).strip() for g in gov_files]
        perf = sum(1 for g in govs if g == "performance")
        if perf == len(govs):
            green(f"  ✅ CPU 调频: performance（{len(govs)} 核全部）")
        else:
            yellow(f"  ⚠️ CPU 调频: {govs[-1]}（{perf}/{len(govs)} 核为 performance）")
        if os.path.isfile("/etc/tmpfiles.d/net-optimize-cpufreq.conf"):
            green("  ✅ CPU 调频持久化已配置")
        else:
            echo("  🔹 CPU 调频持久化未配置")
    else:
        echo("  ℹ️ CPU 调频: 不支持（容器/虚拟化环境）")

    # （4.5.17 起去掉 MPTCP：节点不建 MPTCP 套接字、手机也基本不走，原来的 [2c] 一并删掉）

    # === [3] 游戏 QoS 状态 ===
    c_sep()
    echo("🎮 [3] 游戏低延迟 QoS")
    c_sep()
    qos_scheme = cfg.get("GAME_QOS_SCHEME", "none")
    adaptive_active = run(["systemctl", "is-active", ADAPTIVE_QOS_SERVICE],
                          timeout=5).returncode == 0

    if adaptive_active:
        green("  🔄 自适应 QoS：运行中")
        try:
            aq = json.loads(read_text(ADAPTIVE_CONF) or "{}")
        except Exception:  # noqa
            aq = {}
        thr = aq.get("threshold", 1048576)
        itv = aq.get("interval", 2)
        cd = aq.get("cooldown", 10)
        echo(f"    → 阈值: {thr // 1024} KB/s  采样: {itv}s  冷却: {cd}s")
        echo("    → 流量 ≥ 阈值（入站或出站）→ fq（抢带宽）")
        echo(f"    → 流量 < 阈值 持续 {cd}s → cake/prio（游戏低延迟）")

        if out_iface and have_cmd("tc"):
            cur = iface_root_qdisc(out_iface)
            if cur in ("fq", "mq", "pfifo_fast", "pfifo"):
                yellow(f"    → 当前状态: ⚡ 抢带宽模式 (qdisc={cur})")
            elif cur == "cake":
                green("    → 当前状态: 🎮 游戏低延迟模式 (cake)")
            elif cur == "prio":
                green("    → 当前状态: 🎮 游戏低延迟模式 (prio+fq_codel)")
            else:
                echo(f"    → 当前状态: qdisc={cur}")

        logs = run(["journalctl", "-t", "adaptive-qos", "--no-pager", "-n", "3",
                    "--output=short-iso"], timeout=10,
                   env_extra={"TZ": "Asia/Shanghai"}).stdout.strip()
        if logs:
            echo("    → 最近切换日志（北京时间）:")
            for line in logs.splitlines():
                echo(f"      {line}")
    elif qos_scheme == "cake":
        green("  ✅ QoS 方案: cake diffserv4（4 档自动分流）")
        echo("    → Voice（游戏小包）> Video > Best Effort > Bulk（视频大流）")
        if out_iface and have_cmd("tc"):
            out = run(["tc", "qdisc", "show", "dev", out_iface], timeout=5).stdout
            if re.search(r"cake", out, re.I):
                green("    ✅ cake qdisc 已生效")
                s = run(["tc", "-s", "qdisc", "show", "dev", out_iface],
                        timeout=5).stdout
                keep = False
                shown = 0
                for line in s.splitlines():
                    if re.search(r"cake", line, re.I):
                        keep = True
                    if keep and shown < 6:
                        echo(f"    {line}")
                        shown += 1
            else:
                yellow("    ⚠️ cake qdisc 未在网卡上生效（可能被其他服务覆盖）")
    elif qos_scheme == "prio":
        green("  ✅ QoS 方案: prio + fq_codel（3 档手动分流）")
        echo("    → band 0（高优先）: UDP 小包")
        echo("    → band 1（普通）: 一般流量")
        echo("    → band 2（低优先）: Bulk 流量")
        if out_iface and have_cmd("tc"):
            out = run(["tc", "qdisc", "show", "dev", out_iface], timeout=5).stdout
            if re.search(r"prio", out):
                green("    ✅ prio qdisc 已生效")
                echo("    tc qdisc 详情:")
                for line in out.splitlines()[:8]:
                    echo(f"    {line}")
                fcnt = len([l for l in run(
                    ["tc", "filter", "show", "dev", out_iface, "parent", "1:"],
                    timeout=5).stdout.splitlines() if "filter" in l])
                if fcnt > 0:
                    green(f"    ✅ tc filter 规则: {fcnt} 条")
                else:
                    yellow("    ⚠️ tc filter 未发现")
            else:
                yellow("    ⚠️ prio qdisc 未在网卡上生效（可能被其他服务覆盖）")
    else:
        root, kids = iface_qdiscs(out_iface) if out_iface and have_cmd("tc") else ("", [])
        if root and not (root == "fq" or (root == "mq" and kids and set(kids) == {"fq"})):
            yellow(f"  ⚠️ 出口实际是 {iface_qdisc_label(out_iface)}，不是 fq——{_fq_fix()}")
        elif aggressive:
            echo("  ℹ️ 纯暴力发包：固定 fq + 激进参数，不切换")
        else:
            green("  ✅ 出口用 fq 按流公平（自适应切换：关，菜单 12 → 7 可开）")

    # 老版本 DSCP 残留（4.5.17 起不再打；再跑一次优化或重启就清掉）
    if any(ipt_count(c, PAT_EF) + ipt_count(c, PAT_AF41) for c in V4_CMDS + V6_CMDS if have_cmd(c)):
        yellow("  ⚠️ 还有老版本的 DSCP 标记规则（再跑一次优化或重启会清掉）")

    # === [4] conntrack ===
    c_sep()
    echo("🔗 [4] conntrack / netfilter 状态")
    c_sep()
    if conntrack_available():
        green("✅ nf_conntrack 可用")
        echo(f"  🔸 nf_conntrack_max = {get_sysctl('net.netfilter.nf_conntrack_max')}")
        bl = get_sysctl("net.netfilter.nf_conntrack_tcp_be_liberal")
        if bl == "1":
            green("  ✅ tcp_be_liberal = 1（窗口外的包不误丢）")
        else:
            yellow(f"  ⚠️ tcp_be_liberal = {bl or '?'}（跨境乱序时可能误丢合法包，再跑一次优化即可）")
        echo(f"  🔸 udp_timeout = {get_sysctl('net.netfilter.nf_conntrack_udp_timeout')}")
        echo(f"  🔸 udp_timeout_stream = "
             f"{get_sysctl('net.netfilter.nf_conntrack_udp_timeout_stream')}")
        echo(f"  🔸 tcp_timeout_established = "
             f"{get_sysctl('net.netfilter.nf_conntrack_tcp_timeout_established')}")
        # 哈希桶（扩容到 max/4 减少高并发查表碰撞）
        ct_max = get_sysctl("net.netfilter.nf_conntrack_max")
        ct_hash = read_text("/sys/module/nf_conntrack/parameters/hashsize").strip() or "N/A"
        if ct_hash.isdigit() and ct_max.isdigit() and int(ct_hash) >= int(ct_max) // 4:
            green(f"  ✅ hashsize = {ct_hash}（≥ max/4，碰撞优化已生效）")
        else:
            echo(f"  🔸 hashsize = {ct_hash}（建议 ≥ max/4，重跑主脚本可优化）")
        if os.path.isfile("/etc/modprobe.d/net-optimize-conntrack.conf"):
            green("  ✅ hashsize 持久化已配置（modprobe.d）")
    else:
        yellow("ℹ️ nf_conntrack 未启用")

    if os.path.isfile("/proc/net/nf_conntrack"):
        # 行格式：ipv4/ipv6 2 tcp/udp ...（协议在第 3 列）
        lines = read_text("/proc/net/nf_conntrack").splitlines()
        tcp_c = sum(1 for l in lines if len(l.split()) > 2 and l.split()[2] == "tcp")
        udp_c = sum(1 for l in lines if len(l.split()) > 2 and l.split()[2] == "udp")
        total_c = len(lines)
        echo(f"  🔸 TCP={tcp_c} UDP={udp_c} "
             f"Other={max(total_c - tcp_c - udp_c, 0)} Total={total_c}")
    if have_cmd("conntrack"):
        r = run(["conntrack", "-C"], timeout=10)
        echo(f"  🔸 conntrack -C = "
             f"{r.stdout.strip() if r.returncode == 0 else 'N/A'}")

    ct_found = False
    for cmd in V4_CMDS:
        if not have_cmd(cmd):
            continue
        inv_i = len([l for l in ipt_rules(cmd, "filter", "INPUT")
                     if re.search(r"conntrack.*INVALID.*DROP", l)])
        inv_o = len([l for l in ipt_rules(cmd, "filter", "OUTPUT")
                     if re.search(r"conntrack.*INVALID.*DROP", l)])
        if inv_i >= 1 and inv_o >= 1:
            green(f"✅ INVALID DROP（INPUT+OUTPUT）[{cmd}]")
            ct_found = True
            break
    if not ct_found:
        yellow("⚠️ INVALID DROP 规则不完整")

    # === [5] ulimit ===
    c_sep()
    echo("📂 [5] ulimit / fd")
    c_sep()
    try:
        import resource
        green(f"✅ ulimit -n：{resource.getrlimit(resource.RLIMIT_NOFILE)[0]}")
    except Exception:  # noqa
        echo("  ulimit -n：N/A")
    if os.path.isfile("/etc/security/limits.d/99-net-optimize.conf"):
        green("✅ limits.d 已配置")
    m = re.search(r"^DefaultLimitNOFILE.*$",
                  read_text("/etc/systemd/system.conf"), re.M)
    if m:
        green(f"✅ systemd: {m.group(0)}")

    # === [6] MSS Clamping ===
    c_sep()
    echo("📡 [6] MSS Clamping（IPv4 + IPv6）")
    c_sep()
    for label, cmds in (("IPv4", V4_CMDS), ("IPv6", V6_CMDS)):
        found = False
        for cmd in cmds:
            if not have_cmd(cmd):
                continue
            cnt = ipt_count(cmd, PAT_TCPMSS)
            if cnt == 0:
                continue
            found = True
            if cnt == 1:
                green(f"✅ {label} TCPMSS：1 条 [{cmd}]")
            else:
                yellow(f"⚠️ {label} TCPMSS：{cnt} 条 [{cmd}]")
            out = run([cmd, "-t", "mangle", "-L", "POSTROUTING", "-n", "-v"],
                      timeout=5).stdout
            for line in out.splitlines():
                if "TCPMSS" in line:
                    echo(line)
            break
        if not found:
            echo(f"  ℹ️ {label} TCPMSS：未发现")

    # 实测路径 MTU vs 配置 MSS
    if have_cmd("ping"):
        pmtu = probe_path_mtu_quick()
        if pmtu:
            ideal = pmtu - 40
            rule_mss = cfg.get("MSS_VALUE", "")
            echo(f"  🔸 实测路径 MTU = {pmtu} → 理想 MSS = {ideal}")
            if rule_mss.isdigit():
                if int(rule_mss) == ideal:
                    green(f"  ✅ 配置 MSS={rule_mss} 与实际路径匹配")
                else:
                    yellow(f"  ⚠️ 配置 MSS={rule_mss} ≠ 理想值 {ideal}"
                           f"（重跑主脚本可自动校正）")
        elif not _ping_with_df() and not have_cmd("tracepath"):
            # 【同一条要分开说】体检这边照旧：把"ping 不支持 -M"说成"ICMP 不通"，
            # 会让人对着一条好线路去查防火墙。
            echo("  🔹 这台机的 ping 用不了 -M do、也没有 tracepath，"
                 "量不出路径 MTU，跳过 MSS 匹配检查")
            echo("     想让它能量：apt install -y iputils-ping")
        else:
            echo("  🔹 路径 MTU 探测失败（ICMP 不通），跳过 MSS 匹配检查")
    if os.path.isfile(CONFIG_FILE):
        green("✅ 配置文件：")
        for line in read_text(CONFIG_FILE).splitlines():
            echo(f"   {line}")

    # === [7] initcwnd ===
    c_sep()
    echo("📡 [7] initcwnd / 路由优化")
    c_sep()
    for fam, args in (("IPv4", ["ip", "-4"]), ("IPv6", ["ip", "-6"])):
        gw = run(args + ["route", "show", "default"], timeout=5).stdout
        m = re.search(r"initcwnd (\d+)", gw)
        if m:
            cw = int(m.group(1))
            if fam == "IPv4" and cw >= 64:
                green(f"  ✅ {fam} initcwnd={cw}（激进）")
            else:
                green(f"  ✅ {fam} initcwnd={cw}")
        else:
            echo(f"  🔹 {fam} initcwnd 未设置")

    # === [8] UDP 监听 ===
    c_sep()
    echo("🧷 [8] UDP 监听 / 活跃连接")
    c_sep()
    if have_cmd("ss"):
        out = run(["ss", "-u", "-l", "-n", "-p"], timeout=10).stdout
        for line in out.splitlines()[:20]:
            echo(line)
    if have_cmd("conntrack"):
        echo("✅ conntrack 活跃：")
        for proto in ("udp", "tcp"):
            r = run(["conntrack", "-L", "-p", proto], timeout=15)
            n = len([l for l in r.stdout.splitlines() if l.strip()])
            echo(f"  🔸 {proto.upper()}：{n}")

    # === [9] sysctl 一致性 ===
    c_sep()
    echo("🗂 [9] sysctl 持久化")
    c_sep()
    if os.path.isfile(SYSCTL_AUTH_FILE):
        green(f"✅ 主配置：{SYSCTL_AUTH_FILE}")
    else:
        yellow(f"⚠️ 未发现 {SYSCTL_AUTH_FILE}")
    if os.path.isfile(SYSCTL_OVERRIDE_FILE):
        green(f"✅ Override：{SYSCTL_OVERRIDE_FILE}")
    else:
        yellow(f"⚠️ 未发现 {SYSCTL_OVERRIDE_FILE}")

    if os.path.isfile(SYSCTL_AUTH_FILE):
        echo("  关键项对比：")
        content = read_text(SYSCTL_AUTH_FILE)
        for k in ("net.core.default_qdisc", "net.ipv4.tcp_congestion_control",
                  "net.ipv4.tcp_window_scaling", "net.ipv4.tcp_sack",
                  "net.core.rmem_max", "net.core.wmem_max",
                  "net.ipv4.conf.all.rp_filter", "net.netfilter.nf_conntrack_max",
                  "net.core.busy_poll", "net.ipv4.tcp_thin_linear_timeouts",
                  "net.ipv4.tcp_max_tw_buckets"):
            rt = get_sysctl(k)
            vals = re.findall(rf"^\s*{re.escape(k)}\s*=\s*(.+?)\s*$", content, re.M)
            vals = [v for v in vals if not v.startswith("#")]
            fv = vals[-1] if vals else "N/A"
            rt_n = re.sub(r"\s+", " ", rt).strip()
            fv_n = re.sub(r"\s+", " ", fv).strip()
            if fv_n == "N/A":
                echo(f"    ℹ️ {k}: runtime={rt}")
            elif rt_n != fv_n:
                if k in ("net.core.default_qdisc",
                         "net.ipv4.tcp_congestion_control"):
                    echo(f"    ℹ️ {k}: runtime={rt_n}（外部设置）, file={fv_n}")
                else:
                    yellow(f"    ⚠️ {k}: runtime={rt} file={fv}")
            else:
                green(f"    ✅ {k}: {rt}")

    disabled = len(glob.glob("/etc/sysctl.d/*.disabled-by-net-optimize-*"))
    if disabled > 0:
        yellow(f"  ℹ️ {disabled} 个被禁用的冲突文件")

    # === [10] 开机自启 ===
    c_sep()
    echo("🛠 [10] 开机自启服务")
    c_sep()
    svc_state("net-optimize.service")
    svc_state(f"{ADAPTIVE_QOS_SERVICE}.service",
              cfg.get("ADAPTIVE_DAEMON", "1") == "1" and cfg.get("ADAPTIVE_QOS_MODE", "adaptive") == "adaptive")
    if os.path.isfile(SCRIPT_PATH):
        green(f"✅ 主脚本已安装：{SCRIPT_PATH}（--boot/--daemon 共用）")
    else:
        yellow(f"⚠️ 主脚本缺失：{SCRIPT_PATH}")
    if os.access("/etc/networkd-dispatcher/routable.d/50-initcwnd", os.X_OK):
        green("✅ networkd-dispatcher initcwnd 钩子已安装")
    for old in LEGACY_BASH:
        if os.path.exists(old):
            echo(f"  ℹ️ 老 bash 版遗留还在：{old}（再跑一次优化会清；还有谁在调用的不删）")
    if os.path.isfile(CONNTRACK_MODULES_CONF):
        green("✅ conntrack 模块开机加载")
    if os.path.isfile(QDISC_MODULES_CONF):
        mods = [l.strip() for l in read_text(QDISC_MODULES_CONF).splitlines() if l.strip() and not l.startswith("#")]
        green(f"✅ 队列 / 拥塞算法模块开机加载：{' '.join(mods)}")

    # === [11] Nginx ===
    c_sep()
    echo("🔧 [11] Nginx")
    c_sep()
    if have_cmd("apt-cache"):
        if have_cmd("nginx"):
            ver = run(["nginx", "-v"], timeout=5).stderr.strip().split("/")[-1]
            green(f"✅ Nginx {ver}")
            if run(["systemctl", "is-active", "nginx"], timeout=5).returncode == 0:
                green("✅ 运行中")
            else:
                yellow("⚠️ 未运行")
        else:
            echo("  ℹ️ 未安装")
        if os.path.isfile(NGINX_OFFICIAL_LIST):
            green("✅ nginx.org 官方源已配置")
        if os.path.isfile(NGINX_PIN):
            green("✅ Pin=1001（官方源优先于系统源）")
        if os.path.isfile(NGINX_CRON):
            green("✅ 月度自动升级 cron 已配置（每月 1 号 03:10 北京时间）")
        elif have_cmd("nginx"):
            yellow("⚠️ 装了 nginx 但没挂月度升级 —— 跑一次本模块会补上")

        # --- 谁在用这份 nginx ---
        echo("  —— 在用这份 nginx 的 ——")
        progs = set()
        for label, path in NGINX_CONSUMERS:
            if os.path.isfile(path):
                green(f"  ✅ {label}")
                echo(f"       {path}")
                progs.add(NGINX_CONSUMER_GROUP.get(path, label))
            else:
                echo(f"  ➖ {label}（未配置）")
        # AdGuard 不写 nginx 配置，只共用证书 + reload —— 单独说，别混进计数
        if os.path.isfile("/opt/AdGuardHome/AdGuardHome.yaml"):
            echo("  ℹ️ AdGuardHome：只共用证书并 reload nginx，不写 nginx 配置（不计入）")
        # 【别名】其它 conf.d 文件只报个数，不报文件名 —— 那些名字常常就是域名，
        # 而这份报告是拿去截图问人的。想看是哪些，自己 ls 一眼就行。
        known = {path for _, path in NGINX_CONSUMERS}
        others = [f for f in glob.glob("/etc/nginx/conf.d/*.conf")
                  if f not in known and os.path.basename(f) != "default.conf"]
        if others:
            echo(f"  ℹ️ 另有 {len(others)} 个非本仓库的 conf.d 配置也在用"
                 "（文件名可能含域名，这里不打印；ls /etc/nginx/conf.d/ 自己看）")
        if progs:
            green(f"  合计：{len(progs)} 个本仓库程序在共用（{' + '.join(sorted(progs))}）")
        elif have_cmd("nginx"):
            yellow("  ⚠️ 装了 nginx，但本仓库没有任何程序在用它")

    # === [12] 系统信息 ===
    c_sep()
    echo("💻 [12] 系统信息")
    c_sep()
    echo(f"  {'内核':<10}: {run(['uname', '-r'], timeout=5).stdout.strip()}")
    echo(f"  {'CPU':<10}: {os.cpu_count() or '?'} 核")
    echo(f"  {'内存':<10}: {meminfo_kb('MemTotal') // 1024} MB")
    echo(f"  {'可用':<10}: {meminfo_kb('MemAvailable') // 1024} MB")
    up = run(["uptime", "-p"], timeout=5).stdout.strip()
    echo(f"  {'运行':<10}: {up or '?'}")
    # 【两个版本要分开报】上面横幅打的是【正在跑的这份】的 VERSION，而这里读的是
    # 【装在 /usr/local/sbin 的那份】。菜单跑的是 /etc/bgpeer 下的缓存副本，只有完整
    # 优化流程才会 self_install 把它同步过去 —— 所以 --check 很容易看到两个不同的号。
    # 这不是显示错乱：常驻的 boot 服务、QoS 守护、月度 nginx cron 执行的都是【装着的
    # 那份】。两者不一致 = 那几个常驻的东西还在跑旧代码，得说出来。
    green(f"✅ 正在跑的版本：v{VERSION}")
    if os.path.isfile(SCRIPT_PATH):
        m = re.search(r'VERSION = "([^"]+)"', read_text(SCRIPT_PATH))
        if m and m.group(1) != VERSION:
            yellow(f"⚠️ 已安装的版本：v{m.group(1)}（{SCRIPT_PATH}）—— 和上面不一致")
            echo("   开机恢复 / QoS 守护 / 月度 nginx 升级跑的是【已安装的那份】。")
            echo("   跑一次完整优化（菜单 12 选 1/2/3）就会同步过去。")
        elif m:
            green(f"✅ 已安装的版本：v{m.group(1)}（一致）")
    elif os.path.isfile("/usr/local/sbin/net-optimize-ultimate.sh"):
        m = re.search(r"v\d+\.\d+\.\d+",
                      read_text("/usr/local/sbin/net-optimize-ultimate.sh"))
        if m:
            green(f"✅ 脚本版本：{m.group(0)}（bash 旧版）")
    if ipt_cmd:
        echo(f"  ℹ️ iptables 后端：{ipt_cmd}")
    if out_iface:
        echo(f"  ℹ️ 出口网卡：{out_iface}")
    c_title()
    green("🎉 检测完成")


def main():
    parser = argparse.ArgumentParser(
        description=f"Net-Optimize-Ultimate v{VERSION}（Python 重构版，"
                    "默认执行完整优化）")
    g = parser.add_mutually_exclusive_group()
    g.add_argument("--boot", action="store_true",
                   help="开机恢复模式（原 net-optimize-apply，由 systemd 调用）")
    g.add_argument("--daemon", action="store_true",
                   help="自适应 QoS 守护进程（由 systemd 服务调用）")
    g.add_argument("--nginx-upgrade", action="store_true",
                   help="Nginx 安装/升级（由 cron 调用，输出到日志）")
    g.add_argument("--nginx-ensure", action="store_true",
                   help="确保 nginx 可用：配官方源 + 没装就装上 + 挂月度自动升级"
                        "（由 xy-installer 在真的需要 nginx 时调用，实现共用）")
    g.add_argument("--reapply-initcwnd", action="store_true",
                   help="重新应用 initcwnd（由 networkd-dispatcher 钩子调用）")
    g.add_argument("--check", action="store_true",
                   help="完整状态检测（原 net-optimize-check.sh，带彩色判定）")
    g.add_argument("--reset", action="store_true",
                   help="卸载网络优化：清除全部优化配置，恢复系统默认"
                        "（原 net-optimize-reset.sh）")
    g.add_argument("--status", action="store_true", help="仅打印优化状态报告")
    g.add_argument("--xanmod", action="store_true",
                   help="换 BBRv3 内核（XanMod）：查条件、确认、安装、问要不要重启")
    g.add_argument("--xanmod-remove", action="store_true",
                   help="卸载 XanMod、回到系统内核（节点面板 20 → 5 全部卸载调；配 --yes 免确认、不问重启）")
    parser.add_argument("--yes", action="store_true",
                        help="配合 --xanmod：免掉安装前那一问（重启从不自动）；配合 --xanmod-remove：免确认、不问重启")
    g.add_argument("--self-update", action="store_true",
                   help="只把脚本本体更到最新，不重跑优化、不碰服务（月度 cron 调）")
    g.add_argument("--adaptive", choices=["on", "off"],
                   help="自适应切换（守护进程）开关：只改这一项，不重跑整套优化（菜单 12 → 7 调）")
    g.add_argument("--apply-profile", action="store_true",
                   help="只按节点画像刷新保留端口（xy-installer 在节点变了时调；不重跑优化、不重启服务）")
    g.add_argument("--version", action="store_true", help="打印版本号")
    args, argv = parser.parse_known_args()

    if args.version:
        echo(f"Net-Optimize-Ultimate v{VERSION}")
    elif args.boot:
        require_root()
        cmd_boot_apply()
    elif args.daemon:
        require_root()
        cmd_daemon()
    elif getattr(args, "nginx_upgrade"):
        require_root()
        cmd_nginx_upgrade(reboot_if_upgraded=True)   # 每月 cron 入口：真升级了才自动重启
    elif getattr(args, "nginx_ensure"):
        # 「有功能真的需要 nginx」的入口：配源 + 没装就装 + 挂月度升级。
        # 走这里而不是让调用方自己 apt install，是为了让所有人拿到【同一个源的
        # 同一份 nginx】，并且不管谁先装，月度升级都只有这一条 cron。
        require_root()
        self_install()          # 月度 cron 指向 SCRIPT_PATH，得先把自己落到那儿
        fix_nginx_repo(install_if_missing=True)
    elif getattr(args, "reapply_initcwnd"):
        require_root()
        cmd_reapply_initcwnd()
    elif getattr(args, "apply_profile"):
        require_root()
        cmd_apply_profile()
    elif args.check:
        cmd_check()
    elif args.reset:
        require_root()
        cmd_reset()
    elif args.status:
        print_status()
    elif args.xanmod:
        require_root()
        cmd_xanmod(assume_yes=args.yes)
    elif getattr(args, "xanmod_remove"):
        require_root()
        sys.exit(0 if xanmod_remove(assume_yes=args.yes) else 1)
    elif getattr(args, "self_update"):
        cmd_self_update()
    elif getattr(args, "adaptive", None):
        require_root()
        cmd_adaptive_toggle(args.adaptive == "on")
    else:
        main_optimize(sys.argv[1:])


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:  # noqa  等价 bash 的 ERR trap：定位到出错行
        import traceback
        tb = traceback.extract_tb(sys.exc_info()[2])[-1]
        echo(f"❌ 出错：{tb.filename}:{tb.lineno} -> {tb.line} ({e})")
        sys.exit(1)
