# AGENTS.md · 改码前必读

PS5 Relapse All-in-One 在本服务器上的部署与改码规则。改码前先读，避免重踩旧坑。

## 部署架构

生产环境（`https://psx.ai-news.top`）：

```
浏览器 → Caddy（:80/:443，/etc/caddy/Caddyfile）
       → 127.0.0.1:8055 = systemd psx.service
       → psx-host.py 包装 serve.py
```

- `serve.py`：DNS :53 劫持 + HTTP 后端，内部 import `scripts/payload_store.py` 提供 `/api/payload/*`。DNS 规则在文件顶部：`BLOCKED_SUFFIXES`（索尼系 NXDOMAIN 防升级）、`ALLOWED_DOMAINS`（store/image 放行）、`GUIDE_DOMAIN`（manuals 劫持到本机）。
- 服务管理：`systemctl restart psx` / `systemctl status psx`。`Restart=on-failure` 只在崩溃时拉起，**改码不会自动重载**；重启会让 DNS :53 中断两三秒。
- 真实客户端 IP 从 `X-Forwarded-For` 取（Caddy 反代层），IP 相关改动要考虑这一层。

## 两类文件，生效方式不同

| 文件 | 生效方式 |
| --- | --- |
| 前端 `index.html` / `src/*.js` / `ui.css` | 静态文件，改完即生效（浏览器需硬刷新拿新 JS） |
| 后端 `serve.py` / `scripts/*.py` | **必须 `systemctl restart psx`**，否则进程内存里还是旧代码 |

> 只改后端不重启 = 「新前端 + 旧后端」，单测全绿也会在生产翻车。
> 真实案例：前端改用 `save=kstuff-ng.elf` 换名保存，旧 `_local_target` 不认 → 页面报「无法保存到本站」。

## 勿删的文件

- `payloads/` 仓库自带四个文件，**都勿删**：
  - `elfldr-ps5-1360.elf`、`kexp_2026_05_25.bin` —— 提权链核心，目录站没有，删了站就废
  - `kstuff.elf` —— **1.15-dr-test3-stable（含 fPKG）**。⚠️ GitHub latest 只有 1.11
    （不支持 fPKG 游戏）且 test3 没有 GitHub release，目录站的 kstuff-lite.elf 内容
    会漂移——已从 sync_payloads.SPECS 排除、serve.py REPO_SHIPPED_PAYLOADS 永不懒拉取。
    历史教训：懒拉取曾把它覆盖成 1.11 导致 fPKG 游戏失效，靠
    `git show 5120b23:payloads/kstuff.elf` 从历史恢复。缺失时同法恢复。
  - `payload_map.js` —— 目录快照
  - 其余都是按需缓存，可随时删除重建。
- `certs/` 已 gitignore，无需关心：serve.py 缺证书时用 openssl 自动生成自签 `manuals.playstation.net` 证书（10 年）。生产由 Caddy 终止 TLS 不触发；自托管场景首次启动自动生成（无 openssl 时仅提示 443 不可用）。

## 按需下载机制

serve.py 在 `/payloads/<file>` 缺文件时调 `fetch_remote_payload` 自动拉取并缓存：内置组件走 GitHub Releases（即 `sync_payloads.SPECS`，已排除 kstuff），其余走目录站快照白名单。静态托管（GitHub Pages）无此能力，需先 `python3 scripts/sync_payloads.py --sync` 填充。

## 改码后验证流程

1. **单测全过**：
   ```bash
   python3 scripts/payload_store.py --self-test
   node --test tests/review_regression.test.mjs
   python3 tests/review_regression_test.py
   ```
2. 动过 `serve.py` / `scripts/*.py` → **`systemctl restart psx`**
3. **走真实后端端到端验证**（别只信单测）：
   - 查询：`curl http://127.0.0.1:8055/api/payload/release?repo=<owner>/<repo>`
   - 下载：`/api/payload/fetch?...&async=1` → 轮询 `/api/payload/job?id=...` 到 `done` → 查 `/api/payload/installed` 与 `GET /payloads/library/<file>`（应 200 + `\x7fELF` 魔数）
   - 静态资源已更新：`curl http://127.0.0.1:8055/src/site.js | grep <新函数名>`
4. **清理测试产物**（`payloads/library/` 下载的文件、`.psx-installed.json` 条目），别污染用户数据

## GitHub 加速（统一在 scripts/github_fetch.py，payload_store / sync_payloads 共用）

按用途选线路——`api.github.com` 只有 gh-proxy.com 一类镜像支持（ghfast.top 对 API 返回 403）：

| 用途 | 线路顺序 |
| --- | --- |
| 查询（release 信息） | 直连 → gh-proxy.com → Clash |
| 下载（release 附件） | ghfast.top → gh-proxy.com → Clash → 直连 |

实测（阿里云 ECS，1.9MB 附件）：ghfast.top ≈410KB/s ＞ Clash ≈190KB/s ＞ gh-proxy.com ≈68KB/s ＞ 直连挂起。

配置在 `psx.local.env`（gitignored，参考 `psx.local.env.example`）：

- `PSX_HTTP_PROXY`：本机 HTTP 代理（如 Clash 混合端口 7890）
- `GH_PROXY`：追加镜像（逗号分隔，排在内置镜像前；置空 = 只用内置）

公共镜像常失效/换域名。下载变慢先分别用 `curl`（带 `-x` / 镜像前缀 / 直连）重测各线路，再调 `github_fetch.py` 里 `DEFAULT_RELEASE_MIRRORS` 的顺序。
