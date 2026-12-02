[← 返回主页](../README.md#目录)

# 18. 虚拟组网

主菜单 18 下面两个组网方式并排，各进各的独立脚本，互不影响：

- **1 EasyTier 组网** —— 去中心化 mesh VPN，自己定网络名和密钥，节点之间自己打洞直连。详见 [18. EasyTier 组网](18-easytier.md)。
- **2 Tailscale 组网** —— 中心协调的 mesh VPN（WireGuard 底子），登同一个账号就进同一个 tailnet，机器之间用 `100.64.0.0/10` 的内网 IP 互访。详见 [18. Tailscale 组网](18-tailscale.md)。

两个都是把几台 VPS 连成一个虚拟内网，服务不用再把端口暴露到公网。区别就一点：EasyTier 不用账号、自己定网络名和密钥；Tailscale 要一个账号（Google / GitHub 之类登录），节点归这个账号的 tailnet 管。
