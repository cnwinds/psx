# PS5 Relapse · All-in-One

[Relapse-Exploit](https://github.com/ntfargo/Relapse-Exploit) 的一站式整合版：PS5 浏览器打开本页，点「开始提权」完成破解，再按顺序自动加载 `payloads/` 里的 ELF。提权部分与上游一致，本仓库只负责其后的 ELF 加载与管理。

## 工作流程

```
PS5 浏览器打开本页
│
├ 幕一 · 破解（点「开始提权」后）
│  ├ WebKit 用户态漏洞（JSC 信息泄露 + 结构化克隆池错配）
│  ├ 127.0.0.1:9021 已在监听 → 跳过内核，直接进幕二
│  └ 否则走 Relapse 内核链：内核漏洞 → kexp 拉起 elfldr
│
└ 幕二 · 加载 ELF（可排序、可勾选，按序自动发送，已加载的跳过）
   └ 默认一键链：kstuff → ftpsrv → deadzone → panplay
```

## 组件

Relapse 漏洞链支持 FW 7.00 – 13.60，浏览器 + 内核双阶段提权，自动拉起 `elfldr`（监听 9021，接收并执行 ELF）。其后加载的 ELF：


| 组件                         | 作用                                                                     | 端口   | 来源（版本）                                                                                                                                                |
| -------------------------- | ---------------------------------------------------------------------- | ---- | ----------------------------------------------------------------------------------------------------------------------------------------------------- |
| kstuff.elf                 | 内核补丁：FSELF / FPKG、挂载支持（一切的基础）                                          | —    | [EchoStretch/kstuff-lite](https://github.com/EchoStretch/kstuff-lite) 1.15-dr-test3-stable（FW 1.00–13.60）                                             |
| ftpsrv.elf                 | FTP 文件服务（任意账号可登录）                                                      | 2121 | [ps5-payload-dev/ftpsrv](https://github.com/ps5-payload-dev/ftpsrv) v0.21.1                                                                           |
| ps5-dualsense-deadzone.elf | 摇杆漂移修复（锥形/圆形死区），浏览器校准；设置存主机 `/data/ps5-dualsense-deadzone.conf`，下次自动恢复 | 8089 | [fvaha/…-13.60](https://github.com/fvaha/ps5-dualsense-deadzone-13.60) v0.2-1360（上游 [Iziman127](https://github.com/Iziman127/ps5-dualsense-deadzone)） |
| panplay.elf                | 百度网盘直装盘游，扫码登录安装；**勿与 ShadowMountPlus 同时运行**                            | 8734 | [cnwinds/pan-play](https://github.com/cnwinds/pan-play) v0.16.4                                                                                       |
| shadowmountplus.elf        | 自动扫描 / 挂载 / 安装游戏镜像（.ffpkg / .exfat / .ffpfs）                           | —    | [drakmor/ShadowMountPlus](https://github.com/drakmor/ShadowMountPlus) 1.7beta11                                                                       |
| websrv.elf                 | 网页发送器：PS5 端网页，手机/电脑扫码向主机追发任意 ELF/BIN                                   | 8080 | [ps5-payload-dev/websrv](https://github.com/ps5-payload-dev/websrv) v0.34                                                                             |


**依赖**：kstuff 只需内核漏洞；ShadowMountPlus 需 kstuff-lite v1.07+ 运行中；其余只需 elfldr。

**默认一键链** `kstuff → ftpsrv → deadzone → panplay`（panplay 固定最后）。ShadowMountPlus、websrv 也在 `payloads/`，需要时从幕二搜索加入。浏览器存过顺序的，新内置项排在末尾、默认勾选。

## 使用方法

### 方式一：一站式页面（推荐）

1. 用 GitHub Pages 或局域网托管本仓库，PS5 浏览器打开 `index.html`。PS5 的 DNS 指向自建主机可开启**防升级拦截**与「用户指南」直达入口（见 [DNS 配置](#dns-屏蔽与-ps5-网络配置)）。
2. **幕一「破解」**：PS5 且固件可用时显示「开始提权」。点击后先做 WebKit，再试连 `127.0.0.1:9021`——已在监听就直接进幕二，否则走 Relapse 内核链拉起 elfldr。刷新后 elfldr 仍在时，再点按钮走前一条路径。
3. **幕二「加载」**：提权前即可调整顺序、勾选，或搜索并把 ELF 存进本站（选择记在本机）。日志出现 `elfldr is listening on port 9021` 后出现「一键加载」，按勾选顺序发送。页面用同源 fetch 读 ELF，经 ROP 直写 `127.0.0.1:9021`。
4. 默认链跑完后：FTP 连 `<PS5 IP>:2121` 传文件，`http://<PS5 IP>:8734` 使用盘游，`http://<PS5 IP>:8089` 校准手柄。

### 方式二：PC 手动发送

页面跑完漏洞链后，用 PC 向主机 `9021` 端口发送 ELF。文件不随仓库分发，先 `python scripts/sync_payloads.py --sync` 填充 `payloads/`，或从自建主机 `http://本机IP/payloads/<文件>` 下载：

```bash
# Linux / macOS（IP 换成你的 PS5）
nc 192.168.1.100 9021 < kstuff.elf
nc 192.168.1.100 9021 < ftpsrv.elf
nc 192.168.1.100 9021 < ps5-dualsense-deadzone.elf
nc 192.168.1.100 9021 < panplay.elf          # 盘游（8734）
nc 192.168.1.100 9021 < shadowmountplus.elf  # 可选
nc 192.168.1.100 9021 < websrv.elf           # 可选：网页发送器（8080）
```

Windows 可用 [etaHEN 仓库](https://github.com/etaHEN/etaHEN) 的 `send_payload.ps1`。

## 部署托管


| 方式                   | 说明                                                                                                                                                                         |
| -------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **GitHub Pages**     | 先 `python scripts/sync_payloads.py --sync` 填充 `payloads/`（静态托管无按需下载）→ Fork/推送 → Settings → Pages 选 main 分支 → 用 `https://<用户名>.github.io/psx/` 访问。无 DNS 功能，防升级与「用户指南」入口不可用。 |
| **局域网（Windows 一体化）** | 双击 `start-host.bat`（或 `python serve.py`）：一个进程含 HTTP :80 站点 + HTTPS :443 用户指南（自签证书，警告点继续）+ DNS :53（索尼域名拦截 + manuals 劫持）。需放行防火墙 53/80/443。                                   |
| **NAS 全套自托管（推荐）**    | dnsmasq + nginx 容器，不依赖任何公共 exploit DNS。见 [selfhost/README.md](selfhost/README.md)；不便 SSH 的用 [单文件版](selfhost/onefile/README.md)（一个 YAML 粘贴即部署）。                             |


> Windows 上 :53 被占多为 ICS/移动热点（管理员 `net stop sharedaccess`，或 services.msc 禁用 Internet Connection Sharing）或代理客户端（Clash/mihomo）的 DNS 监听。

## DNS 屏蔽与 PS5 网络配置

自建主机（serve.py / NAS）接管 PS5 的 DNS（UDP 53），是**防手滑升级**的关键，也是「用户指南」直达本站的前提：


| 域名                                                                                                                                      | 行为         | 目的                  |
| --------------------------------------------------------------------------------------------------------------------------------------- | ---------- | ------------------- |
| `manuals.playstation.net`（含子域）                                                                                                          | 劫持 → 主机 IP | PS5「用户指南」直接打开本站     |
| `playstation.net` / `.com` / `sony.com` / `.net` / `psn.com` / `scea.com` / `sonyinteractive.com` / `sonyentertainmentnetwork.com`（含子域） | NXDOMAIN   | 更新、PSN、遥测全部连不出去，防升级 |
| `store.playstation.com` / `image.api.playstation.com`                                                                                   | 放行         | 商店中文信息与游戏封面正常显示     |
| 其余                                                                                                                                      | 转发上游       | 不影响 PS5 浏览其他网站      |


规则在 `serve.py` 顶部（`BLOCKED_SUFFIXES` / `ALLOWED_DOMAINS`），NAS 部署对应 `selfhost/ps5-dnsmasq.conf`（一致）。

**PS5 端配置（一次性）**：

1. 设置 → 网络 → 设定互联网连接 → 选当前 Wi-Fi / 有线 → 高级设定
2. DNS 设置 → 手动
3. **首选 DNS** 填主机 IP（serve.py 启动横幅会打印）；**备用 DNS 留空**——留空才能保证索尼域名一定走本机拦截
4. 其余保持默认（IP 自动 / MTU 自动 / 不使用代理）→ 确定
5. 验证：设置 → 用户指南 应直接进本站（证书警告点继续）；serve.py 控制台出现 `[dns] manuals.playstation.net -> 主机IP` 日志

**注意**：

- 拦截只在本站运行时生效。主机关闭后 PS5 仍指向它 → 索尼域名连不上、其他网站 DNS 超时；临时上网把 PS5 DNS 改回「自动」。
- 想主动升级系统：临时把 DNS 改回「自动」，升级完再改回。

## payload 管理

- **按需下载**：仓库自带提权链（`elfldr-ps5-1360.elf`、`kexp_2026_05_25.bin`，目录站没有、删了站就废）、**`kstuff.elf`（1.15-dr-test3-stable，含 fPKG）**与目录快照（`payload_map.js`）。⚠️ kstuff 必须随仓库分发：GitHub latest 只有 1.11（**不支持 fPKG 游戏**）且 test3 没有发布到 GitHub，serve.py 已把它列入永不懒拉取名单，`sync_payloads.py` 也排除了它——勿删、勿用 sync 覆盖。其余组件在本站首次被请求时自动拉取并缓存到 `payloads/`：内置组件取 GitHub Latest Release（ghfast / Clash 镜像回退），其余取目录站。首次加载某组件多等几秒到几十秒，之后走本地缓存。静态托管无此能力，先 `python scripts/sync_payloads.py --sync`。
- **从目录加入**：幕二搜索框读同源 `payloads/payload_map.js`（自建主机联网时回源 [http://45.56.67.85/payloads/payload_map.js](http://45.56.67.85/payloads/payload_map.js)，失败用仓库快照）。内置项也混在结果里，删掉可再加回。
- **从 GitHub 发布页安装**：把发布页地址粘进搜索框（如 `https://github.com/EchoStretch/kstuff-ng/releases`，也认 `/releases/tag/vX.Y`、`/releases/latest`、`/tree/vX.Y`），本站代取最新发行版，列出 `.elf/.bin` 附件，点「加入」下载到 `payloads/library/`。与内置 ELF 同名时换名保存（如 `kstuff.elf` 存为 `kstuff-ng.elf`）避免覆盖；附件名带版本号的会记模板，「更新版本」时自动检查同仓库新版。**需自建主机，GitHub Pages 无此接口。**
- **更新版本**：点幕二「更新版本」逐项对照（目录条目查目录、声明发行版的查 GitHub latest），以 `library/` 旁 manifest（`.psx-installed.json`）为准——远端有新版且**服务器还没有**才下载；服务器已是目标版本、仅浏览器版本号旧，则只同步 localStorage。
- **命令行同步**：
  ```bash
  python scripts/sync_payloads.py --check   # 对照各仓库 Latest Release
  python scripts/sync_payloads.py --sync    # 下载缺失/过期
  python scripts/sync_panplay.py --readme   # 单独更新 panplay
  ```

  GitHub 加速统一在 \`scripts/github_fetch.py\`，代理配置见 \`psx.local.env\`（参考 \`.example\`）。

## 稳定性提示

- WebKit 阶段可能需多次尝试，卡死就刷新页面。
- 内核阶段可能挂起或 panic，遇到就重启再试。
- 每次重启后 kstuff / ShadowMountPlus 需重新加载（重跑本页流程）。

## 免责声明

本项目仅供**教育与安全研究用途**，仅限在自有/授权设备上使用，不支持盗版或未授权访问。使用风险（系统不稳定、数据丢失、账号封禁等）自行承担，请遵守当地法律法规。

## 致谢

- **Relapse 漏洞链**：Sonic_Iso（内核）、Jordy（WebKit 与内核 bug）、ntfargo、ufm42（漏洞开发）、Dr. Yenyen（测试），以及 TheFlow、SlidyBat、Flatz、cow、nhk、bollarz、Sleirsgoevy、EchoStretch、EarthOnion
- **kstuff 系列**：sleirsgoevy、zecoxao、flatz、idlesauce、buzzer-re、Al-Azif、EchoStretch、drakmor
- **panplay（盘游）**：cnwinds ｜ **ftpsrv / websrv**：John Tornblom（ps5-payload-dev）
- **ps5-dualsense-deadzone**：Iziman127（13.60 适配：fvaha）｜ **ShadowMountPlus**：drakmor
- 页面自动发送思路参考社区 all-in-one host（ps5jb 等）

## License

MIT（见 LICENSE，漏洞链部分版权 Nathan Fargo）。各 payload 遵循其上游协议：kstuff-lite（GPL）、ShadowMountPlus（GPL-3.0）、ps5-dualsense-deadzone（GPL-3.0）、pan-play、websrv（见各上游）。