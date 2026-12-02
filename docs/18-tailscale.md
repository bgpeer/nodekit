[← 返回主页](../README.md#目录)

# 18. Tailscale 组网

主菜单 18 虚拟组网 → 1。把几台机器连成一个虚拟内网，互相用 `100.64.0.0/10` 的内网 IP 访问，服务不用再把端口暴露到公网。Tailscale 是中心协调的 mesh VPN（WireGuard 底子）：装客户端、登同一个账号就进同一个 tailnet，不用开端口、不用自己搭服务器。

跟 EasyTier 的区别：EasyTier 去中心化、自己定网络名和密钥；Tailscale 要一个账号（Google / GitHub 之类登录），节点归这个账号的 tailnet 管。

- **`1 安装 Tailscale`** —— 拉官方安装脚本，按系统走包管理器装客户端，装完校一遍 `tailscale version`。已装就跳过。
- **`2 加入网络（默认开启出口节点）`** —— 去 Tailscale 控制台 → 设置 → 钥匙 → 生成 auth key，粘过来。key 只显示一次，形如 `tskey-auth-…`；别拿 API key（`tskey-api-…` 开头，调接口用的）来登录。Tailscale 没有账号密码登录。
  - key 只在内存里走一趟：粘贴时可见输入，读到只印长度（"已输入 N 位"），传给 tailscale 用 `--auth-key=file:` 指向一张 0600 的临时文件，跑完立刻删；不写配置、不记日志、不进进程命令行。
  - 已经在网络里就不再重复加，要换网络先跑 4 退出登录。
  - 加入成功默认同时开出口节点：先开 IP 转发，再 `tailscale up --advertise-exit-node`；开不起来只报一声，不影响加入，跑 6 再开一次。光 advertise 还不够，控制台批准那步还是要的（见 6 号）。
  - 加入成功记本机 IP、主机名和出口节点开关到 `/etc/bgpeer/tailscale.conf`（0600，不含 key）。
  - 不想用 key 也可以直接跑 `tailscale up`，按给的链接在浏览器里登录。
- **`3 状态`** —— 客户端版本、本机 Tailscale IP 和主机名，再加对端表（在线 / 离线）。对端是空的说明别的机器还没加进来。
- **`4 退出登录`** —— 这台机器离开 tailnet，内网 IP 收回，别的机器就连不上它了。默认选否。
- **`5 卸载 Tailscale`** —— 退出登录，客户端和节点身份一起删，内网就断了。默认选否。
- **`6 出口节点`** —— 这台 VPS 当出口，别的设备流量走它出去。加入网络时默认已经开了，6 号是开关：开着能关，关了能再开；开的时候先开 IP 转发（`net.ipv4.ip_forward` / `net.ipv6.conf.all.forwarding`，写进 `/etc/sysctl.d/99-tailscale.conf`），再 `tailscale up --advertise-exit-node`。
  - 光 advertise 还不够：控制台 → 设备管理 → 这台机器 → Edit route settings → 勾选 Use as exit node → 保存，批了才能用。
  - 手机端：Tailscale App → Exit Node → 选这台机器。关掉：在用它当出口的设备会断网，要确认。状态记在 `/etc/bgpeer/tailscale.conf` 里，退出登录 / 卸载时一起清掉。

手机 / 电脑上也装 Tailscale、登同一个账号，就进同一个网了。控制台 → 设备管理 里能看到每一台机器。
