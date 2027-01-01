# 工作笔记（Claude 每次开工先读）

记的是代码里不好一眼看出来、真机上踩出来的结论。规矩以仓库根目录的 `CLAUDE.md` 为准，这里不重复。
**不写任何安装人信息**：没有域名、IP、商家、机房位置、看了什么片。

## 怎么干活

- 改完：`claude/tests/` 写测试 → `bash claude/run_tests.sh` → 提 PR、squash 合并 → 工作分支重置到最新 main。
  流程细节见技能 `.claude/skills/ship`。
- 真机问题：先让仓库主人跑只读诊断（`claude/tools/`，见技能 `.claude/skills/vps-diag`），拿到原文再改，别凭猜。
- 回复仓库主人用中文、直白，先说结论；他看的是手机终端截图。
- 合并前可以叫审查智能体 `rule-checker` 对一遍 `CLAUDE.md`（泄漏、删功能、屏上文字、误伤播放）。
- 订阅出站连不连得上，容器里有 sing-box 时可以本地实测（11/09 全仓检查用过）：脚本自己的 `sb_*` / `make_sb_*` 造入站和链接
  （`ensure_acme` 换成自签、`_nginx_front` 换成 False），链接 → `link_to_proxy` → `mihomo_to_sb_outbound`，起服务端、客户端两个
  sing-box，curl 走客户端 socks 拿本机小网页。reality 要连外网借握手，测不了；mihomo 不让现编，只能用 PyYAML 对组 / 规则引用。

## media-stack.py 地图（只记关键的）

| 做什么 | 函数 |
|---|---|
| 「4 生成媒体库」 | `do_strm` → 收尾 `strm_finish`（清失效、压原盘、挪布局、报 Emby、建库、后台补时长 / 截封面） |
| 凌晨对齐（cron 04:50） | `do_sync` → `emby_sync_changes(covers=True)` → `align_library` |
| 每小时对齐（白天看片时一直在跑） | `align_library` 里的 `scan_if_grown` → `emby_sync_changes`（不传 covers） |
| 只报变动给 Emby | `emby_notify_changes`（≤300 条，每小时那条也用它，**别改**）；大批量用 `emby_notify_bulk` |
| Emby 里的空壳 | `emby_ghost_items` / `prune_emby_ghosts`（每小时，有两成刹车）/ `clear_retired_ghosts`（撤掉的盘，人点的） |
| 开播门 | `do_heal_gate`（15 秒硬上限）；改它要单独上、等仓库主人实测退出后进度刷新 |
| 「8 更新」 | `update_menu`：1 立即 → `do_update`；2 每月自动开关 → cron 每天 02:30 `do_imgupdate`（3 号起、本月没做成才做，`do_update(auto=True)`） |
| Emby 域名证书（7 设置 → 10） | `emby_domain_menu` → `emby_domain_apply`：签 `*.新底座` → `.env` → `apply_nginx_site`（不过放回）→ 首页 / AutoFilm / MediaWarp 重写重启 → 撤旧那张 |
| Emby 账号（7 设置 → 12） | `emby_accounts_menu` → `_emby_account_menu`；改名 `emby_rename_user`（读回整份资料改 Name 再 POST），改完一律 `_emby_kick`（1.5.404，仓库主人 11/12：改完旧的立刻作废、正在看的也断；先 Playing/Stop 再删设备，Stop 没在真 Emby 上验过），改密码 `emby_set_password`（先重置再设，第二步失败 = 没密码，要醒目报） |
| 装的时候建 Emby 账号 + 自动建 API 密钥（1.5.405） | `emby_first_setup`（走 `/Startup/*` 向导 → 登录 → 密码兜底）→ `emby_make_api_key`（`POST /Auth/Keys?App=MediaWarp`）→ `apply_emby_api_key`；「7 设置 → 1」（1.5.408 起 1 自动更换 / 2 手动更换）：有 Key 时自动 = `emby_rotate_api_key`（拿现在这把再要一把，不用密码）→ `apply_emby_api_key` → `_emby_key_services_refresh`（heald / hls try-restart、开播门 stop —— 它们启动时读 Key）→ `emby_revoke_api_key`；没 Key / 失效走 `_emby_key_auto`。**没在真 Emby 上跑过**：向导接口照最后一版开源代码（`raw.githubusercontent.com/MediaBrowser/Emby/master/MediaBrowser.Api/StartupWizardService.cs`），新版 `/Startup/User` 收不收密码没法确认，所以完成后先拿密码登、登不上拿空密码登再设。等仓库主人新机器装一遍的结果 |
| 脚本经手的 Emby 密码存盘（1.5.406） | `.secrets` 的 `EMBY_PW_<账号 id>`：`emby_pw_save` / `emby_pw_get` / `emby_pw_remember`（按名字找 id）/ `emby_pw_checked`（进账号那一屏拿它登录验一次，对不上作废）。显示在「2 使用信息」和「7 设置 → 12」；不进 CREDENTIALS.txt |
| 「2 使用信息」（`show_info`，1.5.407 按仓库主人给的排法重排） | 开头一句话 → ▸ 网页浏览器访问地址（每个地址下面跟自己的账号密码）→ 常用命令 → 路径 → 网盘挂载 → 媒体库内容 → MetaTube → 容器。原来的「▸ 挂网盘」（去 api.oplist.org 取令牌那段）照他的排法拿掉了，`test_show_info_layout.py` 把关 |
| 第一次安装的问答（`main`，1.5.415） | `simple = not is_installed(...)`：第一次装只问域名 → Cloudflare 令牌（1.5.439 起紧跟域名、账号前面；没域名跳过；已装重跑照旧在「要自动配 nginx」答完后问）→ 一组统一账号（1.5.438：`_ask_unified_account` 问一次、`_apply_unified_account` 映射 Emby / OpenList / 网页入口三份；已有 Emby API Key 时只映射后两份），其余走默认值（`q` / `q_yn`），扫描路径先空着；已装的重跑照旧整套都问、不强制统一。OpenList 用户名在容器起来、密码设好之后才改（`ol_rename_admin` → `_ol_account_apply`）。仓库主人 11/12：「刚开始安装就应该是设置……帐号密码……设置好了直接就安装成功了，然后提示叫人家去挂路径」 |
| 浏览器弹框账号（7 设置 → 11，也是 `media-stack passwd`） | `set_web_credentials`（1.5.403 改成 1 用户名 / 2 密码 / 0 返回，跟另外两个账号一个样子）→ `_web_cred_apply`（htpasswd → .secrets → CREDENTIALS → nginx reload） |
| OpenList 账号（7 设置 → 13，1.5.401） | `ol_account_menu`；用户名 `ol_user(d)`（`.secrets` 的 `OPENLIST_USER`，没有 = admin），改名 `ol_rename_admin`（`/api/me/update`），改密码 `ol_set_admin_password`（`docker exec openlist ./openlist admin set`），收尾 `_ol_account_apply`（两份配置重写 + 各重启一次 + CREDENTIALS）。**再加 OpenList 登录的地方用 `ol_user(d)`，别写死 admin**；`tools/` 里的排查脚本同理（读 `OPENLIST_USER`） |
| 「7 设置」的编号（1.5.402 重排） | 1 API Key / 2 MetaTube 插件 / 3 建库规则 / 4 MetaTube 生效的库 / 5 目录缓存 / 6 季集编号 / 7 几%算播完 / 8 自动截封面 / 9 自动补时长 / 10 域名证书 / 11 浏览器弹框账号 / 12 Emby 账号 / 13 OpenList 账号（仓库主人 11/12：「把三个帐号移的挨着」）。**挪编号要把屏上指路的「7 设置 → N」、docs、xy-installer 里那句一起改**，`test_settings_order.py` 把关 |
| 截封面 | `fill_covers`；按钮 → 后台 `do_covers_mount`；生成后 / 凌晨新片 → `queue_new_covers` → `do_covers_new` |
| 盘那一屏 | `_drive_menu`，公共项 `_drive_std_items` / `_drive_tail_items` |
| 小雅 | 1.5.385 整栏删了（仓库主人：片不多、找不到想看的）；要挂走「4 WebDAV」。卸载里只留带走旧版装的那份 |
| 测试里加载脚本 | `importlib` 按路径加载 `media-stack.py`，再把要隔离的函数换成假的（看 `claude/tests` 里现成的写法） |

## 凌晨定时任务总表（北京时间，10/25 核对过五个脚本 + vps-net）

加新的定时任务先对这张表；带【队】的进 `bgpeer-jobq`，一个跑完再跑下一个，重启后接着跑。

| 时刻 | 任务 | 脚本 | 会重启什么 |
|---|---|---|---|
| 每天 01:00 | AdGuard 更新【队】 | adguard-dns | AdGuard（DNS 断一两秒） |
| 每月 3 日起 02:30 | 镜像自动更新（本月没成就第二天再试，只在 02:00–03:00 起头）【队】 | media-stack | Emby 那几个容器 |
| 每天 02:50 | 节点脚本自更新【队】 | xy-installer | 无 |
| 每天 02:55 | 屏蔽规则 + 放行名单更新【队】（先换本地 cn-block.py 副本，名单 / 规则集有变化才动；菜单 11 → 5 → 2 可关） | cn-block | sing-box（有变化时） |
| 每天 03:00 | whitelist-inject（mack-a 共存用，没装就没有；不进队） | vps-net | 规则变了才重启 mack-a 的 xray |
| 每月 1 日 03:05 | 网络优化脚本自更新【队】（排在 nginx 升级前；新调优参数要手动重跑优化） | net-optimize | 自适应 QoS（出口闲着时） |
| 每月 1 日 03:10 | nginx 升级【队】 | net-optimize | nginx |
| 每天 03:20 | 三大配置重生成【队】 | xy-installer | 无（当 DNS 机、私有解析映射变了时 AdGuard 一两秒，本机解析不走它） |
| 每天 03:30 | 刷新元数据（按盘，默认关）【队】 | media-stack | 无（Emby 后台忙） |
| 每月 2 日 04:00 | 内核更新【队】 | xy-installer | sing-box / xray |
| 每天 04:10 | Emby 脚本自更新【队】 | media-stack | 开播门（没人播时） |
| 每天 04:15 | 刷目录缓存（不进队，要赶 04:20） | media-stack | 无 |
| 每天 04:20 | AutoFilm 扫库（容器自己的定时） | — | 无 |
| 每天 04:50 | 每日对齐【队】 | media-stack | 无 |
| 每小时 :00 / :30、每分钟 | 预热 / 保活 / heal-tick（轻，不进队，有人播就让路） | media-stack | 无 |

两条不进队的（04:15、04:20）是唯一会被挤到的：排在前面的活不许拖过 04:15。

## 真机结论（踩过的坑）

- **net-optimize 别再写 `vm.overcommit_memory = 2`**（10/29 GCP e2-micro 1G 跑完「1 档」整台卡死，4.5.23 起一律 0）：严格提交记账把
  sing-box / xray / AdGuard 这些 Go 进程预留的虚拟内存全算进 commit，1G 机一下顶满，fork 全报 `[Errno 12] Cannot allocate memory`
  （报告全 N/A、MSS 写不进、nginx -v 起不来、reboot 都起不来）。以前只给有容器的机器退回 0，节点自己的 Go 进程没算进去。
  开机恢复 `heal_overcommit` 先把老版本写的 2 改掉。看到一堆 N/A + Errno 12，先查这个。

- **Emby 扫整个库会清掉 strm 条目的音视频轨**（strm 里是网盘路径，重读读不出）。能只报变动就只报变动；
  没人在终端前一律不扫整个库（`emby_scan_wait` 里拦）。
- **Emby 收到「已删除」通知不一定认**：整个主目录都没了时找不到上级去刷，等多久都不删。要删就按条目 id 删
  （`DELETE /Items/{id}`），而且**所在文件夹必须存在**，不然回 404「Could not find a part of the path」——
  临时按 Emby 的 PUID/PGID 建回空文件夹再删。
- **机器重启后 MediaWarp 可能没登录上 OpenList**（容器一起起来，它登录时 OpenList 还没好）：之后每次播放都回 Emby 的
  404「Could not find a part of the path」、播放器闪退，挂载里却能播。`docker restart mediawarp` 就好；每小时那轮由
  `mediawarp_cold_start_broken` 认出来自动重启（1.5.386）；「8 更新」换了 OpenList 容器当场等它起好再重启 MediaWarp（1.5.387）。nginx 每月自动升级只重载 nginx，不会触发。
- **晚高峰夸克接口慢 → Emby 里一直转圈**（10/25）：MediaWarp 问 OpenList 要直链超时（它自己 30 秒放弃回 404），
  跟没登录上（秒回 404、闪退）是两回事；开播门先替它取好地址后就能播。看 `docker logs mediawarp` 里
  「context deadline exceeded」/「failed get link」区分。
- **Emby 收到通知要先攒 60–90 秒才动**，前一两分钟「0」是正常的。
- **115 的直链按来访 UA 签发**：谁要的地址只认谁来下。播放、截封面都要用 `pan115_url(播放器的脸)`。
- **夸克 / 阿里的服务器在阿里云**：仓库主人那台 VPS 晚高峰连它们的接口常超时（本机也超时，不是 Docker 的事），
  晚上阿里系的接口会卡、夸克截封面会断；白天正常。
- **OpenList 的 /d/ 每请求一次就去网盘换一次直链**：ffmpeg 读一部片要请求好几次（开头、文件尾的 moov、三分之一处），
  网盘一抖其中某次就是半截（partial file / Invalid data）。要连读几次的，先 `resolve_once` 换成直链再读。
- **阿里没会员原画限速约 0.7 Mbps**，超清片必卡；转码流不限速。
- **小雅（已删，留着备查）**：开放 token 要走小雅自己那家（auth.xiaoya.pro）拿；它的 /d/ 不带签名一律给提示图；
  播放前要把片转存进自己阿里盘，空间不够就「获取新file id失败」。
- **网页播放器放不了很多 mkv**（HEVC / DTS），测能不能播要用 Hills / Emby 客户端。
- 会话容器会被回收，scratchpad 会清空：测试、笔记一律放仓库 `claude/`。

## 小火箭配置行（10/20 苹果实测，结论已写进 shadowrocket_line）

- 路径 / Host / grpc 服务名：`obfs-uri=` / `obfs-host=`，**不是**分享链接里的 `path=` / `obfsParam=`（那样小火箭读不到，
  请求打到伪装站首页，nginx 日志 200 不是 101）。ws：`obfs=websocket`；httpupgrade：`obfs=httpupgrade`；
  grpc：`obfs=grpc,obfs-uri=服务名`（不带 /）；xhttp：`obfs=xhttp,obfs-uri,obfs-host`。`alpn=http/1.1` 不是解药，别加回去。
- 小火箭握手带 X25519MLKEM768（指纹 Safari26_3）：xray 26.9.8+ 的 reality（²）小火箭能连，不再跳过。
  sing-box 系客户端不带，sing-box 订阅照旧不写：本机的看 `_local_xray_reality`；聚合的成员机由它在 `.links` 末尾报
  `#xray-reality 端口 借用域名`，主机按 (uuid, 端口, 借用域名) 认（`_XR_PEER`，私有解析换地址、改名都不碰这三样）。
  10/29 仓库主人发现成员机的 reality-vision² / reality-grpc 被写进了 sing-box 才补上。
- 还没测出来：VLESS Encryption（量子加密）在配置行里的参数名，目前跳过；单条链接导入实测能连。
- 测写法用 `claude/tools/srtest.py`：同一节点放几种写法生成测试订阅，手机 C 测试一轮就定，别一次猜一种。
- 订阅 .conf 加到小火箭首页刷新报「不能获取订阅节点」：小火箭没连接时直连订阅端口，可能被干扰；先连节点再刷新。

## nginx 443 后面挂了谁（10/22 起）

- 挂在 nginx 后面 = 入站监听 127.0.0.1。sing-box：ws² 家族、sni-split 下的 reality-vision；xray：vless-ws、vmess-ws、
  xhttp-tls（nginx 用 grpc_pass 进 h2c）、sni-split 下的 reality-vision（要跟 sing-box 用不同伪装域名才进分流）。
- 两个核心各一个伪装域名：state 里 `sni` / `sni_xr`，`_xr_sni()` 取 xray 的；nginx stream 只能按 SNI 分，重复了分不开。
- xray 的 reality-grpc² / xhttp² 挂在 vision² 那个 reality 入口后面（sni-split 下）：入口解开 reality 后默认回落到
  nginx 本地 h2c `REALITY_FB_PORT`，按服务名 / 路径分。回落不能按 alpn 配（REALITY 解开后 realAlpn 为空）；
  回落口用 TCP 不用 unix socket（nginx 异常退出留下 .sock 会再也起不来）。删 vision² 入口改名 `reality-entry` 留下，
  零用户照样回落；见 `_xr_entry_fixup`。sing-box 的 reality-grpc¹ 没有回落，还在自己的端口。
- 测抗量子签名要用长证书链的目标站，短链 xray 不签，错的 pqv 也能连；本机测代理记得 `env -u no_proxy`（127.0.0.1 在里面）。
- sing-box 的 grpc-tls（10/23 新增）：自己域名证书的 grpc，nginx 前置时本地明文、nginx 按 /服务名/ grpc_pass；reality-grpc¹ 照旧在自己的端口。
- tuic 有域名真证书时上 UDP 443（nginx / reality 都只占 TCP 443）；`_udp443_ok` 建 IPv6 socket 要包 try（没开 IPv6 的机器报 97）。
- 增删协议、换伪装域名后一律 `_nginx_sync_from_cfg()` 按两个核心【当前配置】重建反代表 + 分流表，nginx -t 不过放回原文件。
- pq（pqv）按 UUID 对链接，不按端口（挂 nginx 后链接端口都是 443）。

## 网络优化 ↔ 节点（节点画像，10/25 起）

- xy-installer 的 `netprofile_sync` 写 `/etc/bgpeer/netprofile.json`（只有端口：两核心入站含 127.0.0.1 的、CDN、订阅、
  nginx 本地 8443-8445、hy2 跳跃段、本机别的服务在听的 TCP），签名对不上 net-optimize config 里的 `PROFILE_SIG`
  才叫 `--apply-profile`（只改 `ip_local_reserved_ports` + sysctl 文件那一行，不重启服务）。调用点：装 / 加 / 删协议、
  CDN 增删、换订阅端口、进面板。
- **老版 net-optimize 绝不能喂新参数**：它用 `parse_known_args`，不认的参数直接忽略、转头跑整套优化。新加子命令一律
  先查本地那份认不认（`"--apply-profile" in 文件`），菜单里的 `--adaptive`、`--xanmod` 同理。
- 挑端口的整段 15000-45000 故意照留：只留在用的端口的话，新协议从挑端口到绑上（下内核、签证书）有几十秒空档，
  出站连接可能正好占走。UDP 监听口不扫：sing-box 替用户发 QUIC / DNS 的客户端套接字在 /proc/net/udp 里跟服务端口一样。
- 节点不开 TFO（内核 `tcp_fastopen=3` 只是允许，套接字不开就不生效）：reality 冒充别人家网站，别人不回 TFO、我们回了
  就露馅；国内运营商还常丢带数据的 SYN。UDP 大缓冲、网卡 UDP GRO 本来就对所有机器开着，不用按画像开关。
- **fq / BBR 模块在哪**（10/25 从 Ubuntu 仓库拆包查的）：24.04 的通用 / 谷歌 / AWS / Azure / 甲骨文内核、22.04 的通用 / 谷歌 / AWS
  内核，`sch_fq`、`tcp_bbr`、`sch_cake` 都在基础 `linux-modules` 包里；24.04 的 `linux-image-kvm` 只是指向通用内核的壳；
  22.04 的 kvm 内核配置是 `# CONFIG_NET_SCH_FQ is not set`、`# CONFIG_TCP_CONG_ADVANCED is not set`（没 fq、没 BBR、没 cake），
  装什么模块都没用。Debian 的仓库这个容器连不上，没拆包核对过。判断走 `kernel_has()` 读 `/boot/config-<内核>`。
- `iface_root_qdisc` 只回网卡的根队列（自适应守护按它判断现在是哪种模式，别改它的返回）；屏上显示用 `iface_qdisc_label`：
  多队列网卡的根是 mq（只是总管），要带上每个队列下面挂的才看得出 fq 在不在跑。
- 要紧的 y/N（跑完问重启、换内核）先 `tcflush` 丢掉还没读的键，再去掉按键码（手机终端碰到 Home / 方向键会塞
  `ESC[H` 这类序列，屏上显示 `^[[H`，跟 y 连成一行就认不出——10/26 DMIT 打了 y 没重启）。面板的 `_ask` 只去按键码、
  不丢键（菜单里连着打编号要留着）。测这类问题用 `pty.fork()` 真往终端里按键，见 `test_netopt_reboot_prompt_4521.py`。
- 端到端测试 `test_netprofile_e2e.py` 在 `unshare --mount --net` 里跑真脚本、真内核参数（/etc 那几个目录盖 tmpfs），
  不碰本机；改保留端口相关的逻辑先跑它。

## 节点私有解析（13 → 4，10/28 起）

- 三选一存在 `/etc/bgpeer/privdns.json`（0600）：`self`（本机当 DNS 机）/ `remote`（本机节点交给外机解析）/ `off`。
  remote 的机器在 `.links` 末尾多一行 `#privdns 私有名 外机DoH`；主机只认节点链接前缀（`aggregated_links`、`cloud_ports`），
  老版主机自动忽略。DNS 机汇总时把「私有名 → IP」写进 AdGuardHome.yaml 的 `user_rules`（`! xy-privdns begin / end` 圈住，
  `$dnsrewrite`），映射存 `privdns-map.json`；名字 / IP 变了才 `systemctl restart AdGuardHome`（没有 AdGuard 的 API 凭据）。
- **AdGuard 重启不碍本机看片**：装 AdGuard 时 `_do_free53` 把本机 resolv.conf 指向公共 DNS，本机进程（含 Emby 容器）不经过它。
- **用 IP 装的**：私有名 `xxx.internal`，只换别的机器汇总它的那份（它自己的订阅地址就是本机 IP，藏了也白藏）。
- **用域名装的**（仓库主人 10/28：「主要的是公网查不出节点的信息」）：节点专用域名「随机.根域名」，公网不建记录；共用证书
  多签 `*.根域名`（同一条 acme.sh 记录、主域名还是节点域名——单开一条 `*.根域名` 记录会撞上 media-stack 给 Emby 签的
  `*.域名` 那条）。重签共用证书的五个地方都带着它：`cert_want_names`、`ensure_acme`、`cert_fix_run`、`cert_install_apply`
  （有 `*.` 就走 DNS-01）、adguard-dns 的菜单 5 和 `_revert_wildcard`（有它就不清令牌）。漏了也不会断：证书盖不住
  （`_privdns_local_meta`）就照用公网域名、`.links` 不报私有名，03:20 那轮顺手重写 `.links`。成员机报的名字必须在它
  公网域名的根域名底下，DNS 机拿它的公网域名解析出 IP。开 / 签证书走 `_node_op_dispatch`（op `privdns-domain`）。
- **先问再换**：谁汇总就由谁去 DNS 问一遍私有名，IP 一个不差才换；问不通这一轮照写真实地址。从关 / 本机切到外机会换新名字
  （整机克隆的机器私有名会重），旧名字在 DNS 机上留 7 天。
- **客户端**：mihomo 的 `proxy-server-nameserver-policy` 从 **v1.19.20** 才有（v1.19.19 的 config.go 里没有）；老内核不认，
  名字混进 `proxy-server-nameserver` 去问公共 DNS，`dns/util.go` 的 `batchExchange` 只把 SERVFAIL / REFUSED 当失败，
  公共 DNS 先回的「查无此名」照样算数 → 时通时不通。policy 不能单独出现（要有 `proxy-server-nameserver`）。
  sing-box 用出站的 `domain_resolver`（1.12+）；不指的话走 `route.default_domain_resolver`（模板里是阿里 DoH），私有名查不到。
  小火箭：`proxy-dns-server` 是全局的（所有节点域名都去问它），`[Host]` 里 `server:` 后面能不能写 DoH 文档没说——
  10/31 起小火箭写 `proxy-dns-server`（`_sr_node_dns`）：被藏节点的 DNS 机（多台取节点多的，`_sr_privdns_pick`）> 自建 DoH > 不写；
  被藏的节点也放回小火箭配置（仓库主人：「群管理员说能用，不用测」「把被藏的节点也加进小火箭吧」）。
  没在 iPhone 上实测，全局、单台、无兜底；用户报小火箭里域名节点全断就先撤这个。节点订阅 .txt 照旧不放被藏的。
  **私有名只许解析节点**（仓库主人 2026-12-28：「假域名本来就不允许被解析的，只允许他解析节点」）：#1258 给普通流量补的
  mihomo nameserver-policy 精确条目 + rules DOMAIN 直连、sing-box dns/route 私有名规则已撤，浏览器打开隐藏域名打不开是预期，
  别再补回去；兜底路写进 nameserver-policy 的那份是拨号用的，保留。`test_privdns_decoy.py` 钉死。
  11/05：模板自己写了 `proxy-dns-server` 的不再整行覆盖——有被藏节点就插最前（逗号隔开，仓库主人说其他两个字段也是逗号），没有就不动；
  自建 DoH 不再塞进小火箭的 `dns-server`（那是管直连 / 按 IP 分流的，`_sr_selfdns` 删了）。
- **对着源码核过**（10/28，mihomo v1.19.33 / sing-box v1.14.4 / AdGuard v0.107.79；容器里不让跑下载来的二进制，只读了源码）：
  mihomo 的 policy 按名字精确匹配，问它不走分流规则（`respect-rules` 管不到这段）；sing-box 出站指了 `domain_resolver`
  就直接问那台、不过 DNS 规则（拿不到 fakeip），A / AAAA 并发问、AAAA 空答不碍事；AdGuard 的 `$dnsrewrite` 只写了 A 时，
  AAAA 回 NOERROR 空答。AdGuard 网页里关了「保护」或「过滤」，`user_rules` 整段不生效，私有名就查不到。
  sing-box 有两条会让**整份配置起不来**：DNS 服务器 detour 到空 direct 出站；域名地址的 DNS 服务器既没 detour 又没
  `domain_resolver`。作者模板（🎯直连 是选择器、有 bootstrap）碰不上，自定义模板会——`_sb_dns_dial` 挡这两条（自建 DNS、私有解析共用）。
- 被藏机器的管理直连规则（`IP-CIDR,真实IP`）去掉（仓库主人 10/28 同意）；测试 `test_privdns.py`（IP 装的）、
  `test_privdns_domain.py`（域名装的）共用 `_fakedoh.py` 起的 TLS 假 AdGuard（按写进 yaml 的规则答），`_doh_ask` 走真握手、真 POST。

## 三个换域名的入口（10/31 起互不干预）

仓库主人：「不要干预emby吧，直接做成不询问，还是在emby设置里面做一个更换域名证书的口子吧，自建DNS里面也做一个……这样他们就互相不干预了」。
- **节点** `15 → 2 更换节点域名`（xy-installer `cert_change_domain_flow` / `cert_change_domain_apply`）：不问 Emby、不动 Emby。
  Emby 跟节点共用证书（软链）时传 `emby_keep`，新证书接着签 `*.Emby底座`；Emby 底座正好是旧节点域名又是自己一张证书时，
  `_acme_forget(old, keep=("*.old",))` 别把它那条撤了。老装法自建 DNS（`_agh_shares_node`）照旧跟着换，屏上指到 13 → 10 先分开。
- **自建 DNS** `13 → 10 更换域名证书`（adguard-dns `change_domain` / `_change_domain_apply`）：签新 + `*.新` → 装 `/etc/ssl/agh` →
  `_agh_tls_retarget` 改 yaml（服务器名、证书路径、清掉贴进去的证书正文）→ 重启等 DoT → 不行整体放回。老装法从这里分出来，
  节点证书不碰。订阅里写着它就叫主脚本 `selfdns-refresh`（老主脚本不认就不叫）。10/31 拿真 AdGuard v0.107.79 跑过改写后的 yaml：DoT 起来、SNI `ID.新域名` 给的是新证书。
- **11/11 仓库主人真机走通 `15 → 2`**（日本机，同根域名换子域名，Emby 另一张证书）：签证书、改 nginx、重写链接都成；查出两处已修——
  换完那一屏「订阅地址」印的是 xy-sub 的 unit 正文（现在印三种订阅新地址 + `.links` 地址）；节点专用域名的 `*.随机段.根域名` 没跟着签
  （`cert_change_domain_apply` 自己拼 names，漏了 `_privdns_root`，是「五个地方都带着它」之外的第六处）。
  **换完客户端里吃证书的协议全 Timeout、reality / CDN 正常 = 客户端（或聚合它的主机）手里还是旧链接**：订阅和 `.links` 的地址都换了 host，
  旧地址证书对不上拉不到，要重新导入；聚合了它的机器要到「3 聚合」换成新的 `.links` 地址。
  同一天第二轮：nginx 443 那条是 `server_name 节点域名 私有名;`，`_nginx_sub_domain` 以前只认「整行就旧域名一个」→ 旧域名留在 nginx 里，
  域名证书管理多出「节点证书盖不住 ✗」。现在按名字逐个换；老机器进面板由 `_nginx_names_heal` 清（只清证书盖不住、又不是现节点域名的）。
  面板 2 的菜单对调了：**1 刷新三大配置、2 更换节点名称前缀**（仓库主人：「选 1 选习惯了」）。
  **换节点域名时私有解析跟着走**（仓库主人：「检测到本机或外机 DNS 开启的时候也要带着把证书给刷新了……手动更换也是更麻烦事」）：
  同根域名 → 沿用原私有名、多签它的泛域名；换了根域名 → 在新根域名下起新私有名一起签、存进 privdns.json、nginx 里旧的换新的
  （新根域名有 `*.根` 泛解析就不起、屏上 ⚠）；私有解析关着 / `.internal` 的不管。换根域名这条只有模拟测试，没真机走过。
- **Emby** `16 → 7 设置 → 10 域名证书`（media-stack `emby_domain_menu`）：见上面 media-stack 地图。IP:端口 装的不在这里改（要重建容器）。

## 卸载（菜单 22，11/09 起）

- 1 代理主体 / 2 网络优化 / 3 自建DNS / 4 自建Emby 各卸各的，都交给那个模块自己的卸载（`_run_module` 拉最新脚本跑它的
  `uninstall` / `remove` / `--reset`）；5 全部卸载要打 `yes`，模块各自的确认用 `--yes` 免掉（adguard-dns `remove --yes`、
  media-stack `uninstall --yes` 连数据目录删、net-optimize `--xanmod-remove --yes` 换回系统内核），全卸完统一问一次重启。
- 5 全部卸载里哪个模块没卸掉（脚本拉不到、镜像缓存是不认 `--yes` 的旧版、它自己报错）：`_uninstall_everything` 返回
  `(要不要重启, 没卸掉的)`，有没卸掉的就留面板（`keep_panel`）、不撤它的证书、不卸 acme.sh、不报「完毕」、回到这一屏（11/10）。
- 卸代理主体时别的模块还在：`bgpeer` 和 `/etc/bgpeer` 留着，只删 `_NODE_OWNED` 里节点自己的文件（第四节：入口不能依附在会消失的东西上）。
  自建DNS 老装法（AdGuardHome.yaml 证书指着 /etc/ssl/sb）证书一删就起不来，先走它自己的卸载；新装法（/etc/ssl/agh）不碰。
- acme.sh：卸节点时撤 /etc/ssl/sb 那条；全部卸载撤本脚本签的全部（/etc/ssl/sb、/etc/ssl/agh、Emby 的 *.底座 → /etc/nginx/certs/底座.crt），
  一条不剩就连 acme.sh 一起卸；还有别人的记录就留着它，CF 令牌没人靠它续期才清（`_acme_cleanup`）。

## 客户端的坑（真机踩过）
- **sing-box 客户端连不上被藏的节点（10/30 已解决）**：SFA（核心 1.15.0-alpha.13，自定义模板）出站上的简写
  `"domain_resolver": "privdns"` 不认，照样拿 route.default_domain_resolver（阿里）解析，私有名查不到；
  改成对象 `{"server": "privdns"}` 就通（仓库主人拿三份测试配置逐个试出来的）。我先猜是 IPv4 被封卡超时，错了。
  模板不用动，_sb_privdns 生成时写对象；没开私有解析什么都不加。
- **sing-box 节点域名不走国内 DNS**（10/30）：直连 1.1.1.1 DoH 在仓库主人手机 4G 上带不带 SNI 都不通，指自建 DNS 才通 →
  `_sb_node_dns`：模板 nodedns → 自建 DNS → 私有解析那台 → 都没有不动。小火箭也是阿里解析节点，`[Host] 域名 = server:DoH`
  能不能用还没在苹果上测（srtest.py pdns B 就是这个写法），没测前不改。


- **Bettbox 推荐换成 ClashMi**（仓库主人 10/24）：Bettbox 用自己一套 DNS / 规则 / TUN 复写盖掉订阅里的原生配置
  （我们配的「自己域名走国内 DoH 直连、嗅探 853」这些全被覆盖），结果同一台机、同一批节点在电信下 ClashMi 全绿、
  Bettbox 全红。关键是**它在软件层关掉复写也不回退到订阅原生配置**（要么用它的、要么空的），没救。这是客户端的设计
  缺陷，服务器 / 订阅端改不了，也不该为迁就它改订阅（会搞坏别的正常客户端）。ClashMi 能真正关掉软件复写 / TUN 复写、
  走原生配置，全协议实测通。之前查 Bettbox 私人 DNS 连不上、给它提 PR（见任务 #26/#27），是同一类毛病。
- **封 IP 看客户端里节点通不通，别信 nmap 裸扫**：nmap `-Pn -p 443` 回 `filtered` 不代表节点不通——GFW / 运营商会丢掉
  裸 SYN 扫描，而 reality / 真实代理流量照过（伪装起作用）。同一台日本机，nmap 443 filtered、ClashMi 里全节点却 110~170ms 全通。
  判「是不是封 IP」以客户端实连为准；真要用 nmap，先把手机代理彻底关掉（开着的话 TUN 本地答 SYN，延迟 0.4ms 是假 open）。
- **IP 被封 TCP、UDP 照通**（10/29，美国 CN2 GIA 那台 DMIT）：客户端里这台的 TCP 协议全挂（reality / vision / ws / trojan /
  anytls / grpc，端口各不相同），hy2 / tuic 照通。判法：anytls 和 hy2 / tuic 是同一个 sing-box，UDP 通、TCP 断 = 服务没挂、
  是路上拦了 TCP；再从**境外另一台**机器 `timeout 5 bash -c '</dev/tcp/域名/443'` 测，通 = 机器没事、国内到它的 TCP 被封
  （在这台自己身上测自己不算数，自己连自己永远通）。这几天的改动（网络优化换队列 / 保留端口、私有解析）都不碰入站 TCP。
  处理：换 IP 后改 Cloudflare 里的记录（用域名装的，链接 / 订阅都按域名，不用动）；CDN 能救急，但走 Cloudflare 就用不上 CN2 GIA。
  IPv4 被封 IPv6 可能还通：机器上 `curl -6 -sI` 随便一个境外大站看出网（精简系统的 ping 不认 `-6`、也不认 v6 地址），
  国内通不通用 itdog 的 IPv6 Tcping（普通 Tcping 只收 IPv4），填 `[地址]:443`。DMIT 那台 IPv6 全国通（10/29）。
  节点都听双栈（sing-box `::`、xray 0.0.0.0 在 Go 里本来就是双栈、nginx 有 `[::]:443`）；订阅小服务以前只听 0.0.0.0，
  1.1.164 起双栈。用法：节点域名 A + AAAA 都留，客户端 IPv4 连不上自己换 IPv6；地址带 `ff:fe` 的是按网卡算的，重启不变。
  10/29 实测走通：DMIT 加 AAAA 后 TCP 节点全绿。卡过的一步是**手机没 IPv6**（Termux 关代理后 `curl -6` 查本机地址的国内站没结果）——
  手机 APN 协议改 IPv4/IPv6、开关一次飞行模式就有了；FlClash 设置里也有个 IPv6 开关会盖掉订阅里的 `ipv6: true`。
  17 有 IPv6 回程了（v1.1.165）：DMIT 实测 IPv6 去联通 / 移动走 CMIN2(AS58807)、去电信走 163。我先凭前缀说成 CMI，错了——线路判定只信逐跳 ASN。
- **节点专用域名（13 → 4）真机第一次走通**（10/29 DMIT）：一路踩了三个坑，都已修——
  1. 节点域名是根域名的子域时，`*.根域名` 盖住它，Let's Encrypt 拒签「redundant with a wildcard」→ 名字改成 `随机.随机段.根域名`、证书签 `*.随机段.根域名`；
  2. 传给 acme.sh 的名字按现有证书顺序（`*.dom` 在前），新证书进了 `*.dom_ecc`，`install-cert -d dom` 导出老证书 → 签发时 dom 排第一；
  3. 服务端 httpupgrade / xhttp 写了 host 就校验 Host，节点专用域名被拒「bad host」→ 服务端不写 host，老配置开的时候去掉。
  名字只在证书里，Cloudflare 里**不要**给它建记录（仓库主人建过一条那种随机段的泛解析，让他删了）。客户端查 IP 走 DNS 机的 DoH（TCP）：
  DMIT IPv4 TCP 被封，只有有 IPv6 的网络查得到——DNS 机最好放 IPv4 好的机器。

## 写测试 / 改更新路径时记着（11/10 全仓检查）

- **脚本换自己的四条路都是「先 compile、版本不比本机旧才换」**：02:50 `_auto_self_update`、`bgpeer` 命令（`BGPEER_WRAPPER`）、
  模块脚本 `ensure_remote_script`、菜单 20 → 1 `update_script`（最后这条 11/10 才补上）。`fetch_url` 会退到 jsDelivr（缓存最长
  12 小时）和公共反代，拿到旧版 / 半截 / 报错页都有可能；再加更新入口照这个规矩。
- **`claude/` 里的占位写法有测试把关**（`test_claude_folder.py`）：IP 只能是首段一位数的（`1.2.3.4`）或 127.0.0.1，
  网址的主机名要以 `.example` 结尾（`https://wl.example/…`），RFC 5737 那几个网段、`example.com` 都会被当成泄漏拦下。
- **容器里的 Python 是 3.13**：`ssl.create_default_context` 默认严格验证书，自签测试 CA 要带 keyUsage、签出的证书要带
  authorityKeyIdentifier（`_fakedoh.py` 已补），不然 `test_privdns*.py` 报 CA cert does not include key usage extension。
  脚本本身要能在 3.8 上跑：`ruff check --target-version py38 --select F` 能查出新语法（f 串里复用外层引号、match 这些）。
- **订阅小服务（`_SUB_SERVER_PY`）的回包是照真 nginx 逐字节对过的**（11/10，仓库主人：「那就做吧」）：不用 `http.server`，
  自己写的请求解析 + 长连接。改它之前先 `apt-get install -y nginx`（容器里装得上）再跑 `test_sub_like_nginx.py`——第八节会起一个
  真 nginx、同一批请求当场对；没装 nginx 那节跳过，只剩写死的期望值。长连接用 Go 客户端测过（mihomo / sing-box 拉订阅用的
  net/http：连拉、并发 60、服务端断开空闲连接后再拉都正常），小火箭没法在容器里测。
  11/10 仓库主人真机（v1.1.216，安卓）：进面板出「订阅服务已更新」后，sing-box 客户端和 Clash 系客户端刷新订阅都正常；小火箭（苹果）还没人测过。nginx 对「报了 ALPN 却没有 http/1.x」
  是回 no_application_protocol 警报（`openssl s_client` 打的「No ALPN negotiated」看不出来，要看原始字节）。
- **media-stack 带密码 / Key 的文件一律 `write_atomic(…, 0o600)`**（11/10，1.5.397）：`write_atomic` 默认是 0644，少写一个参数
  新文件就人人可读——「8 更新」重写 mediawarp / autofilm 的 config.yaml 就这么漏了很久（安装时是 0600）。清单在 `SECRET_FILES`，
  老装机由 `harden_secret_files` 收（do_update、do_selfupdate 各过一遍）；`test_ms_secret_perms.py` 用 AST 把关：写这几类文件的
  `write_atomic` 没带 0o600、或者又出现 `open(…, "w")` 直接写的都会红。再加带密码的文件记得进清单。
- **media-stack 生成的配置可以拿真工具验**（11/10 全仓检查用过，没查出毛病）：`gen_nginx_site(cfg)` 包一层 `http {}` 跑 `nginx -t`
  （容器里 `apt-get install -y nginx` 装得上，是 1.24，不认 `http2 on;`，`http2_directive=False` 那套能过）；`gen_compose(cfg)` 跑
  `docker compose -f … config -q`（要给 DATA_ROOT / PUID / PGID / TZ 四个环境变量）。cfg 要哪些键看 `test_ms_secret_perms.py` 第四节。
- **`save_ms_state` 的读和写包在一把 flock 里**（11/10，1.5.398，仓库主人：「该怎么修改就怎么修改吧」）：开播门、常驻补时长、每分钟那轮、
  菜单都写同一个 media-stack.json，以前没锁，后写的会把先写的那一项盖回旧值（容器里 6 个进程各写 150 项，900 项只剩 156）。
  它在开播门的路上：等锁最多 `MS_STATE_LOCK_WAIT`（2 秒），等不到照老办法直接写，绝不卡人；锁文件在 `/run/lock`。
  **1.5.399：开播门进程等锁上限设成 0、常驻补时长 50 毫秒**——仓库主人 11/11 报退出后进度「有时立刻刷新了有时没有」；门里「停止播放」
  是先 `note_play()`（会写状态文件）再放行的，锁被别人占着放行就被拖住。没法在容器里证明就是它，先把加锁多出来的等待从播放路上拿掉；
  还不稳就不是锁的事（1.5.398 以前也有过，见 `rescue_hold` 的注释），让他跑 `claude/tools/progwatch.py` 贴结果。
  **11/11 晚仓库主人确认：1.5.399 上退出播放后进度刷新「稳了」**——锁留着，开播门不等锁这个做法算实测过了；之后可以正常往 media-stack 合别的。
  `write_atomic` 的临时文件名带了线程号（多线程同时写不会把半截文件顶上去）。**这条单独上的，等仓库主人实测「退出后进度刷新」；
  他说不对就先退这个 PR。** 没解决的：调用方自己「读一项 → 改 → 存回去」的（`heal_gate_busy`、`heal_fail` 这类）两个进程同改
  同一项还是会丢一边，那些本来就带时间戳、会自己恢复，没动。
- **CDN 量子加密（10 → 6）11/11 对过一遍逻辑，没毛病**（`test_cdn_quantum.py`，以前一个测试都没有）：开关时的内核 / 钥匙 / 配置、失败还原、
  链接和三种订阅。真连接没测——容器里下得到 xray / mihomo，但跑下载来的二进制会被拦，别再试。
  CDN 优选的测速是在 VPS 上测 VPS→CF 边缘；CF 的 IP 是任播的，同一个 IP 从手机连到的是另一个机房，VPS 上测的快慢不代表手机上的。
  真正按手机这头挑的是客户端对那 5 条候选做的 URLTest，或者用户自己在本地测完走「2 手动填」。
  「10 → 2 → 6 只测延时」（11/11 加，`lat_only`）：不下载，延时最低的一批复测 3 次取中间值；结果里 `mbps` 是 None，用到它的地方要判。
- cn-block：菜单 1 关掉 = `remove_cn_block(keep_cfg=True)`，状态文件留着（enabled=false）；菜单 6 / 命令行 `remove` 才删状态。

- **OpenList 的几件事（11/12 读它的源码对的，容器里起不了真的）**：登录失败按来访 IP 计数，5 次锁 5 分钟（脚本所有登录是同一个 IP，
  核对账号时别连着错）；`./openlist admin set` 失败也回 0（只在日志里报错），成没成要靠登录验；它的输出里有一行 `username: 真名`；
  令牌里带着用户名和改密码的时刻，改了任一个旧令牌就 401（换链服务 / 开播门遇到 401 会现读 `.secrets` 重登）。
  会话容器里 `dockerd` 起得来，但拉镜像起容器被环境拦了，别再试；要对接口就 `curl raw.githubusercontent.com/OpenListTeam/OpenList/main/…` 读源码。
- **写进 YAML 的账号密码走 `_yaml_scalar`**：纯字母数字照原样（老装机配置一个字不变，不然「8 更新」会多重启一次 MediaWarp），其余加单引号。

- **夸克时好时坏先查接口地址（11/12 真机，日本机器）**：`open-api-drive.quark.cn` 每次解析给的 IPv4 不一样，其中一段从那台机器 15 秒连不上、
  另一个 1 秒通。本机 curl 永远是好的（有 IPv6，自己绕开），容器里只有 IPv4、5 次 4 次超时 —— **别拿本机 curl 的结果当容器的**。
  查法：`getent ahostsv4` 拿地址 + `curl --resolve` 逐个连；容器里 `docker exec openlist wget` 连几次看秒数；OpenList 日志里是
  `dial tcp … i/o timeout` / `TLS handshake timeout`。换哪家 DNS 都是同一批地址。修法是 `ol_route_check`（1.5.409）：坏的避开、
  挑最快的写进容器 hosts（`# pinned` 结尾的行），挂在每小时保活 / 体检 / 「8 更新」/ `media-stack route`。真机 11/12 验过：6 个地址 5 个坏，钉上那 1 个好的后夸克能播了（hosts 写进去不用重启 OpenList 就生效）。
  1.5.430：**慢的也算坏**（`OL_ROUTE_SLOW_S` = 1.5 秒握手）—— OpenList 夸克 Init 总共 5 秒，选路屏全 ✔、握手 2～4 秒照样超时（真机 11/13）。
  夸克要二维码超时会撤掉、重新选路、自动再试一次。
  1.5.427：选路平时只查**已挂着**的盘；重装后夸克还没挂，扫码要二维码（OpenList 只给 5 秒）抽到坏地址就「网盘接口超时」。
  现在三种扫码挂盘在建存储之前先 `ol_route_before_mount(d, key)`。
  1.5.412 把阿里盘（`openapi.alipan.com`）和 115（`webapi.115.com` / `proapi.115.com`）加进 `OL_ROUTE_TABLE`，域名照 OpenList 驱动源码核对
  （`drivers/aliyundrive_open/util.go`、`SheltonZhu/115driver` 的 `pkg/driver/api.go`）；只查挂着的盘（`_route_hosts`）；再加盘先去源码核对域名。
  1.5.411 加了两样（仓库主人：「两件一起做吧要做就做好」）：单独一条 cron 每 5 分钟查（`ROUTE_CRON` → `route-tick`）；IPv4 全坏时的后路 —— 本机 IPv6 中转
  （`ROUTE6_UNIT` → `do_route6_relay`，容器连假地址 `OL_ROUTE6_IP:443` → 一条 DNAT → 中转 → IPv6），`_route6_on` / `_route6_off` 管起停和 iptables。**中转没在真机验过**
  （DNAT、INPUT 放行、容器里实连这几步都只在测试里走过）。**新加 `media-stack xxx` 命令要在 bash 壳的 case 里也登记**（1.5.409 漏过，敲下去是「未知命令」）。
  表象曾被误会成「换 API Key 换坏了」—— 其实是换 Key 重启 MediaWarp 清了直链缓存，夸克每一集都得重新去要。

- **新版 OpenList 新装后库里没有管理员（11/12 真机全新重装踩到）**：只有给了环境变量 `OPENLIST_ADMIN_PASSWORD` 才自己建 admin，否则等网页向导
  `POST /api/public/init/setup`；`GET /api/public/init_status` 看状态。这时 `./openlist admin set` 报 failed get admin user 但**退出码 0**，
  1.5.415 及以前就这样印了个假的 ✔，之后所有 OpenList 登录都失败（挂盘报「登不上 OpenList」）。1.5.416：`ol_init_status` / `ol_init_setup` /
  `ol_ensure_admin`，安装、`_ol_token` 登不上时、「8 更新」、进「7 设置 → 13」都会补建。**外部命令的退出码不能当成功的证据，要拿结果验**。
  同一次重装验到的：`emby_first_setup` 在真 Emby（4.10）上通了，账号和 API 密钥都自动建好。
- **扫码挂盘不问路径（1.5.416）**：`ask_mount` 默认路径没被占就不问；挂上后 `scan_whole_mount` 把扫描路径填成整个盘 + 一行提示。
  之前那一问是仓库主人自己要的（想挂成 `/115网盘`），11/12 他重装时在这一问里填了网盘里的文件夹，改口不要问了。

- **夸克 TV「设备数超限」（11/13 真机重装）**：夸克 App「登录设备」里带「网盘使用权限」的设备有名额，旧设备写着「未登录」也占着；卸载删了本机数据，
  夸克那头的绑定还在。解除绑定后重扫就好。1.5.418 三种盘等满了统一问 `qr_wait_more`（回车再等，n 放弃 —— 仓库主人点名用 n 不用 q）。扫码三处 1.5.417 改成 `qr_wait_login` 自动等（OpenList 的 QuarkTV `Init` 有 query_token 时只是去问一声、不重新出码，
  所以反复 disable/enable 轮询是安全的）。

- **挑目录那一屏（`_pick_dirs`，1.5.419）**：屏上只说 编号 / y / n（仓库主人 11/13 定的）；`.` `..` `*` 贴路径 多个编号 都还认，只是不占屏。
  所有盘和「不扫的目录」共用这一个函数，改一处全一样。

- **扫描路径：往小里收（1.5.421）**：`_drive_paths_menu` 以前只会往大里并（`merge_scan_paths`），整个盘在扫时再挑子目录只回一句灰字「没有加」。
  1.5.416 让扫码后默认扫整个盘、还提示「来这里缩小」，结果缩不了（真机 11/13）。现在挑的都落在某条已有的大路径底下就问「确认缩小范围？」（默认否）再替换。
  **教训：改一处默认行为（自动填整个盘）要把它指向的下一步（缩小）实际走一遍。**

- **全新安装后第一次「4 生成媒体库」动漫「共0季」（11/13 真机）**：`strm_finish` 里 `align_library`（含剧集编号 .nfo）跑在 `auto_libraries_apply` 建库之前，
  那一刻 Emby 里没有库、处理 0 个；库建好后没人再跑。1.5.423：建库那步返回 `made + added`，新建了就再 `align_library` 一遍。
  老装机库早在，看不出这个缺口 —— **改流程顺序要想一遍「全新安装第一次跑」这条路**。修完还没在真机验（等仓库主人再生成一次）。

- **MetaTube 默认带上 + 每晚自动更新（1.5.426）**：首次安装 `metatube_preinstall`（起容器之前放插件、写设置文件、compose 加服务端）；
  `do_selfupdate` 里 `metatube_auto_update`（`_metatube_release` 比 `metatube_ver`，有新版且 `play_quiet` 才换 + 重启 Emby，结果记进 selfupdate.json 的 `metatube`）。
  **全新安装那条没在真机跑过**（插件随 Emby 第一次启动加载）。
- **MetaTube 装完自动走完（1.5.424 / 425）**：`metatube_apply_rules`（生效范围照规则的 `mt`，真机验过）+ `metatube_write_server`
  （写 `emby/config/plugins/configurations/MetaTube.json` 的 `Server`，赶在重启 Emby 之前）。1.5.424 调的是 Emby `/Plugins/{Id}/Configuration`，真机回 HTTP 500 ——
  MetaTube 的 Emby 版是 `BasePluginSimpleUI` 新式插件，设置不走那个接口，存在那个 JSON 文件里（文件名和格式是仓库主人在网页填过一次后贴回来确认的）。
  **Emby 新式插件都这样：先看 `plugins/configurations/` 里的文件，别猜接口。** 仓库主人的原则：规则文件里已经写了的事不要再问一遍；装一个东西就把它装到能用。

## 仓库主人的偏好

- 屏上精简、整齐；危险操作醒目一行 + 默认否；功能不许悄悄删。
- **子菜单做完一项留在这一屏接着选，回车 / 0 直接回主菜单**（11/11：「这个不要显示直接回退到主页」）：面板 2、17 已经这样
  （函数返回 True，主菜单就不再问「按回车返回主菜单」）。再做新的子菜单照这个来；别的老子菜单他没提的先不动。
- **仓库里（笔记、注释、文档、测试、提交说明、PR 说明）一个真名字都不写**（10/30 仓库主人：「不要把我的私有DNS写到里面去了暴露了」）：
  他的域名、子域名、私有名的随机段、DoH 的 ClientID 路径、IP / 网段、机器名一律换成 `node.根域名`、`随机.随机段.根域名`、
  `xy<随机>`、文档网段（RFC 5737 / 3849）这类占位。截图里看得到的也算，照抄进来就是泄漏。
- 长时间跑的东西必须有进度（「卡在这里好长时间了，也没显示是不是在运行」）。
- 不要扫整个库；凌晨 / 每小时的活不许误伤播放。
- 说话要实在：没在真机上测过的就说没测过。

## 安装回滚 / 端口占位（11/19 起）

- **全部重装有回滚**：`run()` 先快照两核心配置 + state.json + 链接 + nginx 配置（`_snapshot_install`），
  本体 `_run_install` 任一步失败就整体回滚（`_rollback_install`：文件放回去、服务恢复到安装前的跑/停状态，
  新装的撤干净 `disable --now`）。写配置先写临时文件、校验通过才原子替换（`_write_core_cfg`），旧配置不先截断。
  证书文件不进快照：装的过程中签的新证书盖同一个域名，留着无害。`takeover` 卸载别人是故意的、不可逆，不回滚。
- **端口挑到就绑住不放**：`next_port()` / `_pick_sub_port()` 挑到端口当场 `hold_port()`（v4 + v6 都绑），
  服务起来前才松开（`_release_ports_for` 在 `write_service` / `systemctl restart` 之前），堵住挑端口到起服务
  之间几十秒的 TOCTOU。UDP 协议（hy2/tuic）按 UDP 占位，`port_free()` 也加了 `proto` 参数。
  443 钉点（reality-443）腾出来后也先占住。订阅端口同样占住，`serve_sub` 起服务前松开。
- **CLI 参数跟交互同一套校验**（`_cli_validate`）：`--domain` / `--email` / `--sni` / `--sni-xr` 格式不对直接
  `ap.error`；`--hy2-ports` 格式 + UDP 冲突都查（全新安装不算自己的旧节点），撞上直接报错退出。
  交互里 `ask_hy2_range` 格式不对不再静默回默认，改成红字重填。
- **`_udp_ports_in_use` 的 ss 解析别按固定列号抠**：有的 ss 带 Netid 列、有的不带（这台容器就不带），
  按列号抠会把对端 `0.0.0.0:*` 当成本地、冲突全漏。现在找行里第一个「:数字端口」结尾的字段当本地地址。
- **shell 注入**：域名 / 邮箱 / 伪装域名拼进 `openssl` / `acme.sh` 的地方都加了 `shlex.quote`
  （`ensure_acme`、`cert_install_apply`、换域名、撤证书、下载 `_dl`、sing-box 版本号那几处）。
  没动的是：固定服务名 / 常量路径 / 内部算出来的端口（int）和 iptables 规则、vnstat 网卡名这类内部值，
  以及 `takeover` 按固定清单删服务/目录 —— 它们到不了用户输入，动了反而容易改坏。

## 家宽落地机（菜单 9，12/28 批准先做架构、2027-01-01 真机验证）

- 多落地（2027-01-01 仓库主人要求逐个添加/逐个删除）：状态 `home-egress.json` 0600
  改为 `{"landings":[…],"split","rules","presets","split_target"}`；老单落地自动迁移为
  第一项（凭据/名字/开关不丢）。每个落地独立 ss2022 入站（tag `home-egress-in`/`-2`…）、
  SOCKS5 出站、节点名（同名上标 ¹²³ 去重）、UDP/加入配置开关、连通测试、删除（确认+后果说明，
  删分流出口自动回落第一个，删最后一个清规则+状态文件）。
- 入口 ss2022 `2022-blake3-aes-128-gcm`（密钥 `ss2022_key()` 定长 base64）：无域名/证书/SNI
  依赖，三种 443 布局、私有 DNS 隐藏域名、聚合全兼容；ss:// 链接走现有管线三格式。
  老 aes-256-gcm 存量迁移时换 method+新密钥（端口/节点名不变），`_home_load` 迁移即落盘
  （密钥不能每次加载都换），`_home_links_heal` 触发 apply（cfg-auto/主菜单/菜单 9）。
- 分流：开关/规则全局共用一套，命中走 `split_target` 指定落地（默认第一个，菜单 9→3→3 选）；
  家宽节点入站永远走自己那个落地。优先级 BT > cn-block > 家宽 > 直出。BT 关时若家宽分流开，
  sniff/sniffing 要留（`_bt_apply_*` 已互让）。UDP 每落地独立、默认关 = 入站 TCP only +
  分流命中 UDP reject/block，绝不直出；落地挂不回退。凭据只进核心配置+状态文件，
  聚合只带 ss 节点链接；无落地配置逐字节不变；重装钩子 `home_reapply()` 返回链接列表。
- 菜单 9（2027-01-01 仓库主人规格重排）：1 添加新落地 / 2 管理落地（当前 N 个；选一个进
  子菜单：1 修改 2 改名 3 UDP 4 加入配置 5 测试 6 删除这个落地）/ 3 按目标域名分流
  规则出口（当前关/开；子菜单：1 分流开关 2 分流规则（当前 N 条）3 分流出口（当前
  落地名））/ 4 写入订阅配置（全局一键开关：全部落地统一写入/移出、仿 CDN 全有全无；
  单落地加入配置开关保留作精细控制，两层共用 `in_sub`，混合时顶层报「部分（x/y）」、
  拨一次全部写入；关着时新加落地跟随关）。
- 2027-01-01 真机（Proxy-Seller ISP 一周）：出口纽约通、UDP 不支持；发现家宽链接被
  `_home_sync_link` append 到 NODE_FILE 的 `# 订阅链接:` 尾部之后、订阅读不到（测试夹具
  缺尾部假绿）。已改走 `_node_file_parts()` 只进链接段 + 尾部误置链接清理 + 自愈，
  并按 CDN 模式加 `in_sub` 加入配置开关（默认开，关时核心/分流保留；菜单 9→4 再加全局一键开关）。
- 节点名不加中转机前缀（2027-01-01 仓库主人：「前面加了日本他就会被
  扫进日本那个组」）：`_home_link` 不拼 `_tag(prefix,…)`，存量带前缀链接由
  `_home_sync_links` 按状态 link/入站端口识别替换。命名规格同日定版：没填名
  节点名「SOCKS5」，填了「名称·SOCKS5」（`_home_node_name`；存量老默认
  「家宽/家宽2」按没填算、自愈改名）。家宽节点不进任何 url-test 自动
  选择组（国家/其他/全部自动选择，三格式）：按 ss2022 识别（`_is_home_node`，
  本脚本只有家宽入口是 ss2022；外部聚合 ss2022 一并当家宽、只影响自动组），
  mihomo exclude-filter 精确名单、sing-box urltest 展开剔除、小火箭显式成员/
  regex 负向前瞻；select 服务组保留手动选。同名去重同日定版（仓库主人：
  「SOCKS5 这个名称你做过去重复吧，都是一样的你要用小¹²³这样的来区分吧」）：
  单机多落地 `_home_display_names` 按全部落地算、撞名统一上标前缀
  （¹SOCKS5/²SOCKS5），菜单与订阅链接共用；存量旧去重名 SOCKS5-2/SOCKS52/
  家宽2 按没填算、自愈改名；聚合 `_dedup_names` 先剥旧上标按本名重新编号
  （两台各双 SOCKS5 → ¹²³⁴，不叠 ¹¹）。**坑（同日真机）**：为排家宽让 `_mihomo_cn_isolate`/
  `_sr_cn_isolate` 在无中国节点时也跑，但 🎯直连 分支没设防，无条件插
  🇨🇳中国自动选择引用、组却只在有中国节点时生成 → FlClash 整份配置加载失败
  （跟 us 扫美国组无关，是中国组悬空引用）。直连分支必须 `and cn` 设防，
  三格式都查「被引用的组都存在」。
- 分流规则三类（2027-01-01 仓库主人规格）：添加规则子菜单 1 域名/IP / 2 geosite /
  3 geoip / 0 返回，都支持逗号批量。状态统一存字符串（域名/IP 段/`geosite:openai`/
  `geoip:us`），列表显示即类型、可逐个删，预设/手加兼容。类别来自 bgpeer/rules
  （geo/<kind>/<类别>.srs 等五格式，每天同步 Loyalsoldier）：sing-box 远程 rule_set
  （tag `home-geo-` 前缀，jsDelivr URL、download_detour 直连、24h 更新、cache_file
  持久化，同 cn-block 打法；清理只撤 home-geo、cnblk- 不动，无规则集时撤自己开的
  cache_file）；xray 无 srs，用 routing `geosite:`/`geoip:` 引用 + Loyalsoldier 原版
  dat（rules 类别即从这两份 dat 拆的；dat 放 XRAY_DIR，unit 带
  `XRAY_LOCATION_ASSET`，write_service 新装自带、老机器 `_home_ensure_dat` 就地补
  unit 行；dat 缺了下载、超 7 天刷新、失败留旧）。类别添加时 HEAD 校验 srs 存在
  （jsDelivr→raw，两源 404=不存在提示忽略，网络问题=无法校验忽略；只有确认存在
  才加，写错类别注入远程 rule_set 会让 sing-box 起不来）；别名 claude→anthropic
  （rules 无 claude 类别）。xray dat 不齐或类别不在 dat 里（自定义类别）→ apply
  校验失败自动降级去 geo 引用重试 + 屏上提示，sing-box 侧照常，不陪绑整份 apply。
  刷新（2027-01-01 仓库主人定版）：每天 cfg-auto 03:20 自动刷 xray dat（变了才重启
  xray；sing-box 靠 rule_set 24h 自更新不每天重启）；分流规则界面 4「刷新规则集」
  手动立即刷（dat 强下 + 清 sb cache.db 逼重拉重启，起不来还原旧缓存）。刷新前先
  校验类别还在：类别没了/网络校验不了整批不刷、保留旧的并提示。
- 本地模拟：claude/tests/test_home_egress.py 起假 SOCKS5 服务端测认证/转发/错密码/UDP，
  并覆盖多落地逐个增删、ss2022 三格式、老状态迁移、自愈、geo 规则两核引用/校验忽略/降级。
- 菜单 11 手动放行规则三类（2027-01-01 仓库主人规格，同家宽分流）：菜单 4 改
  「放行规则（手动添加，优先于不放行）」，子菜单 1 域名/IP / 2 geosite / 3 geoip /
  4 删除已添加规则（分类子菜单 1/2/3/0，逐个删）/ 0 返回，都支持逗号批量。
  **语义**：手动规则（wl_domains/wl_ips/wl_geosite/wl_geoip）优先级最高、永远生效；
  「不放行」只关作者名单与自定义名单链接（仓库主人：「不放行就是一开始的选择，
  下面添的规则应该要大于这个里面的不放行」）。注入顺序：手动（inline +
  cnblk-manual-<kind>-<类别> 远程 srs）→ 作者/自定义名单 → CN 域名/IP 拦；
  清理只认 cnblk-，家宽 home-geo- 互不误删。类别校验/别名同家宽（写错忽略、
  claude→anthropic）；刷新复用既有：每天 02:55 自动 + 菜单 5 立即更新，
  _wl_sig 指纹含手动 geo。cn-block 只注入 sing-box（xray 侧无 cn 屏蔽，老设计）。
- cn-block 补 xray（2027-01-01 仓库主人：「给xray补上，那我这套放行规则还有用吗」——
  放行规则两核共用同一套）：cn-block.py 内 _apply_xray 用 routing geosite:/geoip:
  引用 + Loyalsoldier dat（同家宽 dat 机制/同一份文件，_ensure_dat 缺了下载/超 7 天
  刷新/失败留旧、unit 补 XRAY_LOCATION_ASSET；每天 02:55 refresh 顺手 _dat_refresh，
  变了才重启 xray）。xray 规则带 ruleTag cnblk-（manual-domain/manual-ip/wl/cn-site/
  cn-ip），清理只认它，家宽/BT 不误删；插入 BT 之后，xy-installer 家宽插入扫描同样
  跳过 cnblk-，优先级 BT > cn-block > 家宽 > 直出两核一致。语义同 sing-box：手动
  永远放行、不放行只关作者/自定义名单（_cnblk_data 两核共用一份数据，srs 探活跳过的
  类别/tag 两核一起跳）。降级：类别不在 dat → 去放行 geo 引用、CN 拦保留；dat 不齐 →
  xray 一条不注入（旧 cnblk 一并撤，免 dat 没了重启起不来）+ 屏上提示，sing-box 照常，
  任一核成功算开启。单核机器（只有 xray）也能开。关/卸载 _remove_xray 清 xray 侧。
  cn-block VERSION 升 1.0.1（自更新只升不降，test_cnblock_selfupdate_sha256 同步）。
