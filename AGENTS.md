# AGENTS.md · 自动化代理 / 协作者注意事项

本仓库（PS5 Relapse All-in-One）在这台服务器上的真实部署与改码规则。改码前先读这里，避免踩已经踩过的坑。

## 部署架构（生产环境）

```
浏览器 ── https://psx.ai-news.top
            │
        Caddy（:80/:443，配置 /etc/caddy/Caddyfile）
            │  reverse_proxy
            ▼
   127.0.0.1:8055 = systemd 服务 psx.service
   /usr/bin/python3 /usr/local/bin/psx-host.py
   （包装 /root/psx/serve.py：DNS :53 劫持 + HTTP 后端，
     内部 import scripts/payload_store.py 提供 /api/payload/*）
   DNS 拦截规则在 serve.py 顶部：BLOCKED_SUFFIXES（索尼系 NXDOMAIN 防升级）、
   ALLOWED_DOMAINS（store/image 例外放行）、GUIDE_DOMAIN（manuals 劫持到本机）
```

- 服务管理：`systemctl restart psx` / `systemctl status psx`（`Restart=on-failure` 只在崩溃时拉起，**改码不会自动重载**）
- 重启会让 DNS :53 中断两三秒
- psx-host.py 会从 `X-Forwarded-For` 取真实客户端 IP，IP 识别相关改动要考虑 caddy 反代这一层

## certs/ 自动生成、payloads/ 按需下载（勿当垃圾清理）

- `certs/` 已不入库（gitignored）：serve.py 启动时缺证书会用 openssl 自动生成自签的
  manuals.playstation.net 证书（10 年）。生产 psx-host 由 Caddy 终止 TLS，不触发；
  自托管 Windows/NAS 场景首次启动自动生成。本机没有 openssl 时仅提示 443 不可用。
- `payloads/` 仓库只带：elfldr-ps5-1360.elf、kexp_2026_05_25.bin（提权链核心，目录站
  没有、删了站就废，**勿删**）与 payload_map.js 快照。其余组件二进制不入库：serve.py
  在 /payloads/<file> 缺文件时调 fetch_remote_payload 按需拉取（内置六件套走
  GitHub Releases，即 sync_payloads.SPECS；其余走目录站快照白名单）并缓存。
  `payloads/` 下除上述三个文件外的内容都是按需缓存，可随时删除重建。
  静态托管（GitHub Pages）无此能力，先跑 scripts/sync_payloads.py --sync。
## 教训一：改完 Python 必须重启 psx.service

前端（`index.html` / `src/*.js` / `ui.css`）是静态文件，改完即生效（浏览器需硬刷新拿新 JS）。
但 `serve.py`、`scripts/payload_store.py` 等任何 Python 改动，**必须 `systemctl restart psx`**，否则进程内存里还是旧代码，出现「新前端 + 旧后端」组合。

真实翻车案例：前端新增「发行版附件与内置 ELF 同名时换名保存」(`save=kstuff-ng.elf`)，后端旧 `_local_target` 不认这个规则 → 页面报「无法保存到本站」。单测全绿也救不了运行中的旧进程。

## 改码后的固定验证流程

1. 单测全过：`python3 scripts/payload_store.py --self-test`、`node --test tests/review_regression.test.mjs`、`python3 tests/review_regression_test.py`
2. **`systemctl restart psx`**（只要动过 serve.py / scripts/*.py）
3. 端到端走真实后端验证（不要只跑单测）：
   - `curl http://127.0.0.1:8055/api/payload/release?repo=<owner>/<repo>`
   - 涉及下载的：发起 `/api/payload/fetch?...&async=1`，轮询 `/api/payload/job?id=...` 到 `done`，再查 `/api/payload/installed` 和 `GET /payloads/library/<file>`（应返回 200 + `\x7fELF` 魔数）
   - 确认静态资源已是新内容：`curl http://127.0.0.1:8055/src/site.js | grep <新函数名>`
4. 测试产物（下载到 `payloads/library/` 的文件、manifest `.psx-installed.json` 条目）用完要清掉，避免污染用户数据

## GitHub 加速线路（统一在 scripts/github_fetch.py，payload_store / sync_payloads 共用）

- 实测（阿里云 ECS，1.9MB 附件）：`ghfast.top` ≈ 410KB/s（~5s）＞ 本机 Clash ≈ 190KB/s（~10s）＞ `gh-proxy.com` ≈ 68KB/s（~28s）＞ 直连 github.com 挂起
- **`api.github.com` 只有 gh-proxy.com 一类镜像支持**（ghfast.top 对 API 返回 403/Invalid），所以按用途选线路：
  - 查询（release 信息）：直连 → gh-proxy.com → Clash
  - 下载（release 附件）：ghfast.top → gh-proxy.com → Clash → 直连
- 配置入口：`psx.local.env`（gitignored，参考 `psx.local.env.example`）
  - `PSX_HTTP_PROXY`：本机 HTTP 代理（如 Clash 混合端口 7890，服务器上常驻）
  - `GH_PROXY`：追加自定义镜像（逗号分隔，排在内置镜像前）；置空 = 只用内置镜像
- 公共镜像经常失效/换域名，若下载变慢先重测各线路（curl 分别带 `-x` / 镜像前缀 / 直连），再调整 `github_fetch.py` 里 `DEFAULT_RELEASE_MIRRORS` 的顺序