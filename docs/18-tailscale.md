[← 返回主页](../README.md#目录)

# 18. Tailscale 组网

主菜单 18 虚拟组网 → 1。把几台机器连成一个虚拟内网，互相用 `100.64.0.0/10` 的内网 IP 访问，服务不用再把端口暴露到公网。Tailscale 是中心协调的 mesh VPN（WireGuard 底子）：装客户端、登同一个账号就进同一个 tailnet，不用开端口、不用自己搭服务器。

跟 EasyTier 的区别：EasyTier 去中心化、自己定网络名和密钥；Tailscale 要一个账号（Google / GitHub 之类登录），节点归这个账号的 tailnet 管。

- **`1 安装 Tailscale`** —— 拉官方安装脚本，按系统走包管理器装客户端，装完校一遍 `tailscale version`。已装就跳过。
- **`2 加入网络（默认开启出口节点）`** —— 去 Tailscale 控制台 → 设置 → 钥匙 → 生成 auth key，粘过来。key 只显示一次，形如 `tskey-auth-…`；别拿 API key（`tskey-api-…` 开头，调接口用的）来登录。Tailscale 没有账号密码登录。
  - 粘贴时可见输入，读到只印长度（"已输入 N 位"），传给 tailscale 用 `--auth-key=file:` 指向一张 0600 的临时文件，跑完立刻删；不记日志、不进进程命令行。
  - 加入成功后 key **自动存进 `/etc/bgpeer/tailscale.key`（0600，只存 key 本身）**，生成配置时自动调用，不用每次重填。存的时候提醒一句：请确认这把 key 是**可重复用**的（生成时勾了 Reusable）——一次性的加入时就花掉了，存了也没用；脚本从 key 本身看不出是不是可重复用。
  - 已经在网络里就不再重复加，要换网络先跑 4 退出登录。
  - 加入成功默认同时开出口节点：先开 IP 转发，再 `tailscale up --advertise-exit-node`；开不起来只报一声，不影响加入，跑 6 再开一次。光 advertise 还不够，控制台批准那步还是要的（见 6 号）。
  - 加入成功记本机 IP、主机名和出口节点开关到 `/etc/bgpeer/tailscale.conf`（0600，不含 key）。
  - 不想用 key 也可以直接跑 `tailscale up`，按给的链接在浏览器里登录。
- **`3 状态`** —— 客户端版本、本机 Tailscale IP 和主机名，再加对端表（在线 / 离线）。对端是空的说明别的机器还没加进来。
- **`4 退出登录`** —— 这台机器离开 tailnet，内网 IP 收回，别的机器就连不上它了。存的 auth key 也一起删掉，生成配置时不再带 Tailscale 节点。默认选否。
- **`5 卸载 Tailscale`** —— 退出登录，客户端和节点身份一起删，内网就断了。存的 auth key 也一起删掉。默认选否。
- **`6 出口节点`** —— 这台 VPS 当出口，别的设备流量走它出去。加入网络时默认已经开了，6 号是开关：开着能关，关了能再开；开的时候先开 IP 转发（`net.ipv4.ip_forward` / `net.ipv6.conf.all.forwarding`，写进 `/etc/sysctl.d/99-tailscale.conf`），再 `tailscale up --advertise-exit-node`。
  - 光 advertise 还不够：控制台 → 设备管理 → 这台机器 → Edit route settings → 勾选 Use as exit node → 保存，批了才能用。
  - 手机端：Tailscale App → Exit Node → 选这台机器。关掉：在用它当出口的设备会断网，要确认。状态记在 `/etc/bgpeer/tailscale.conf` 里，退出登录 / 卸载时一起清掉。
- **`7 保存 Auth Key（写入配置用）`** —— 给已经加进网络的老机器补存 key，不用重新加入：粘过来就存进同一个 `/etc/bgpeer/tailscale.key`，同样校验拒绝 API key、同样只印长度。已存过就显示"已保存（N 位）"，不显示 key。换一把就重新粘一次。
- **`8 写入三大配置`** —— 开关：Tailscale 节点写进三大配置 / 从三大配置里拿掉。**默认开着**（只要 key 存着，重生成就带上，跟 1.0.5 一样）；没存 key 时显示关着、按了提示先去 7 号存 key。
  - 开 → 关：马上把三份配置重生成一遍（不带 Tailscale），不是只改个标志等下次 03:20；关掉是拿掉东西的操作，要红字确认，默认否。**key 本身留着**，下次想加回来再开就行，不用重新粘。
  - 关 → 开：马上重生成一遍（带上 Tailscale），不用确认。
  - 开关状态存在 `/etc/bgpeer/tailscale-sub.flag`（0600，写 on/off；没有=开），状态屏（3 号）也显示它。退出登录 / 卸载删 key 时，开关状态一起清掉。
- **`9 设置出口节点（sing-box 用）`** —— 给 sing-box 的 `exit_node` 填出口节点：IP（`100.64.0.0/10` 段内）或 MagicDNS 名。聚合机没加进网络、没有本机 IP，靠这个值告诉它出口节点是谁；不用先加进网络也能设，存的是给配置用的，跟 7 号存 key 一个道理。填错了（不在 tailnet 段内的 IP、带空格）会红字提示重填。还有个清除选项。存进 `/etc/bgpeer/tailscale-exit-node`（0600），设完下次生成配置（03:20 或菜单 2 刷新）时生效，退出登录 / 卸载时跟 key、开关一起清掉。mihomo 不用填：它用 `auto:any` 自动选。

手机 / 电脑上也装 Tailscale、登同一个账号，就进同一个网了。控制台 → 设备管理 里能看到每一台机器。

## auth key 存一次，生成配置自动调用

key 存进 `/etc/bgpeer/tailscale.key`（0600、仅 root 可读）之后，主脚本生成三份配置时自动把它带上；没存 key 时三份配置跟现在完全一样，一个字不多。每天 03:20 的三份配置重生成也会自动带上，不用另加定时任务。**8 号开关关着时也不带**——三份配置跟没存 key 时一个字不多，key 本身还留着，下次开回来不用重新粘。

- **mihomo YAML**：proxies 里加一个 `Tailscale` 节点（`type: tailscale`，`auth-key` 从 key 文件取，`udp: true`，`exit-node: auto:any`），再加两条规则把 tailnet 流量指过去：`IP-CIDR,100.64.0.0/10` 和 MagicDNS 的 `DOMAIN-SUFFIX,ts.net`。只让 tailnet 流量走它，别的流量保持现有分流不变。
  - 只填 key 只能进 tailnet：不配 `exit-node` 时，目标不在 tailnet 路由范围内直接失败，不回落直连，面板里点它测速（公网地址）必然 Timeout。`exit-node: auto:any` 让它自动选 tailnet 里可用的出口节点，不用写死某台机器的 IP（聚合机没加进网络，写不了自己的 IP）。tailnet 里没有任何出口节点时，点它上外网还是失败（只走 tailnet 内流量不受影响）；第一次连超时是正常的，节点是懒启动，第一条连接触发时才开始连，多试一次就行。
  - 节点不进随机测速组：生成时只有测速组（`URLTEST_COMMON`、`COUNTRY_COMMON`）的 `exclude-type` 会补上 `tailscale`；手动 select 分组共用的 `AUTO_COMMON` 不动，`exclude-type` 还是 `direct`，靠 `include-all` 把它扫进去，面板上能看到、能手动点（用户模板一个字不动）。
  - mihomo 的 Tailscale 出站要内核 v1.19.25 以上才有；老客户端的 mihomo 认不出这个节点会起不来，升级客户端再拉订阅。
- **sing-box JSON**：endpoints 里加一个 tailscale endpoint（`tag: Tailscale`，`auth_key` 从 key 文件取），route 里加一条 `100.64.0.0/10`（和 `ts.net` 域名）走它的规则；手动 selector（🌍代理、抖音、TikTok 等）的 outbounds 里追加 `Tailscale`，SFA 面板里能看到、能手动点（selector 写它的 tag 就能解析到 endpoint）。urltest 组（♻️自动选择、各国随机）和写死成员的特殊分组（⛩️阿里腾讯、🎯直连、🤡漏网之鱼）不加。sing-box 1.12.0 以上才有 Tailscale endpoint。`exit_node` 的优先级：(1) 9 号存的出口节点；(2) 没有存值时，本机已加入且出口节点开着就填本机 100.x IP；(3) 都没有就不填，点它上外网一样 Timeout，只走 tailnet 内流量不受影响——sing-box 的 `exit_node` 只认 IP 或 MagicDNS 名，不认 `auto:any`。
- **小火箭 conf**：只加一条规则 `IP-CIDR,100.64.0.0/10,TAILSCALE,no-resolve`——`TAILSCALE` 是小火箭开了 Tailscale 隧道后的内置策略名。**key 本身不进 .conf**：小火箭的 Tailscale 是 App 里单独的开关，auth key 还得在 App 里填，订阅里只有这条规则。

⚠ **订阅里现在带有 Tailscale auth key**：生成时终端会印一句警告——订阅链接给谁，谁就能拿这把 key 进你的 tailnet。别把带 key 的订阅发给别人；换 key 就跑 7 号重新粘一次（订阅下次重生成就用新的），退网 / 卸载会把存的 key 一起删掉。
